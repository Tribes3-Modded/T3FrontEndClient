"""Check cooked Unreal menu armor against an exported community catalog."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from phoenix_menu_panels import CLASSES, cooked_armor_asset_paths, cooked_armor_suit_index
RETAIL_SUIT = re.compile(
    r'Topaz/Content/Topaz/Equipment/Appearance/Suits/([^/]+)/EA_Suit_([A-Za-z0-9_]+)\.uasset'
)
PAK_MOUNT = re.compile(r' with mount point "([^"]*)"')
PAK_MEMBER = re.compile(r'"([^"]+)" offset:')
PAK_PROJECT_CONTENT = re.compile(r'^(?:\.\./)*TribesRecovered/Content/(.+)$')


def retail_candidates(members, keys):
    """Report matching retained retail definitions without guessing ambiguous suits."""
    matches = {key: set() for key in keys}
    if not members:
        return matches
    weights = {weight: re.compile(rf'(?:^|_){weight}(?:A)?(?=_|$)') for weight in CLASSES}
    with members.open('rb') as stream:
        for line in stream:
            path = json.loads(line)['path']
            match = RETAIL_SUIT.fullmatch(path)
            if not match:
                continue
            group, name = match.groups()
            for weight, pattern in weights.items():
                if not pattern.search(name):
                    continue
                variant = re.sub(r'[^a-z0-9]+', '-', pattern.sub('', name).lower()).strip('-')
                qualified = weight, variant + '-' + group.lower()
                key = qualified if qualified in matches else (weight, variant)
                if key in matches:
                    matches[key].add(path)
    return matches


def cooked_packages(tool, paks):
    packages = set()
    for pak in paks:
        listed = subprocess.run([str(tool), str(pak), '-List'], capture_output=True, check=True)
        entries = listed.stdout.decode(errors='replace')
        mount = PAK_MOUNT.search(entries)
        prefix = mount[1] if mount else ''
        for member in PAK_MEMBER.findall(entries):
            path = PAK_PROJECT_CONTENT.fullmatch(prefix + member)
            if path:
                packages.add(path[1])
    return packages


def coverage(catalog, index, packages, retail):
    suits = cooked_armor_suit_index(index)
    if set(catalog) != set(CLASSES) or set(suits) != set(CLASSES):
        raise ValueError('The community catalog and cooked index must both contain each armor class.')
    rows = []
    for weight in CLASSES:
        keys = catalog[weight]
        extra = suits[weight].keys() - keys.keys()
        if extra:
            raise ValueError(f'Unknown {weight} cooked armor keys: {", ".join(sorted(extra))}')
        for key, label in sorted(keys.items()):
            asset = suits[weight].get(key)
            if key == 'custom':
                state = 'custom-selection'
                if asset is not None:
                    raise ValueError(f'{weight} Custom needs a player-specific assembly.')
            elif asset is None:
                state = 'needs-cook'
            else:
                paths = cooked_armor_asset_paths(asset, index)
                if not paths:
                    raise ValueError(f'Invalid cooked mesh entry for {weight}/{key}.')
                stems = [path.removeprefix('/Game/').split('.', 1)[0] for path in paths]
                required = {stem + suffix for stem in stems for suffix in ('.uasset', '.uexp')}
                state = 'cooked' if required <= packages else 'missing-from-pak'
            rows.append({'class': weight, 'key': key, 'label': label, 'status': state,
                         'asset': asset, 'retail_candidates': sorted(retail[weight, key])})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True, help='Class and suit labels from armor-suits.')
    parser.add_argument('--index', type=Path, required=True, help='Phoenix-Cooked-Armor.json from the menu package.')
    parser.add_argument('--unrealpak', type=Path, required=True)
    parser.add_argument('--pak', type=Path, action='append', required=True)
    parser.add_argument('--retail-members', type=Path, help='Optional retained REA members.jsonl.')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    catalog = json.loads(args.catalog.read_bytes())
    index = json.loads(args.index.read_bytes())
    keys = {(weight, key) for weight in CLASSES for key in catalog[weight]}
    rows = coverage(catalog, index, cooked_packages(args.unrealpak, args.pak),
                    retail_candidates(args.retail_members, keys))
    if args.report:
        args.report.write_text(json.dumps(rows, indent=2) + '\n', encoding='utf-8')
    for weight in CLASSES:
        fixed = [row for row in rows if row['class'] == weight and row['status'] != 'custom-selection']
        complete = sum(row['status'] == 'cooked' for row in fixed)
        print(f'{weight}: {complete}/{len(fixed)} fixed entries in cooked PAKs')
    return 1 if any(row['status'] in {'needs-cook', 'missing-from-pak'} for row in rows) else 0


if __name__ == '__main__':
    raise SystemExit(main())
