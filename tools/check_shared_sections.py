"""Keep the shared rules in AGENTS.md the same in all five Tribes3-Modded repositories (T3BackEndServer#1002).

A shared section sits between ``<!-- shared: start <name> -->`` and ``<!-- shared: end -->``. shared-sections.json
holds the SHA-256 of each one, and is the same file in every repository. This file is too. CONTRIBUTING.md is shared as a whole.

    python tools/check_shared_sections.py                         this repository's own text matches its record
    python tools/check_shared_sections.py --peer ../T3DevKit ...  and those checkouts hold the same record and text
    python tools/check_shared_sections.py --write                 after an approved change, in every repository

To change a shared rule, change it in all five repositories. Text for one repository goes outside the markers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = 'shared-sections.json'
PAGE = 'CONTRIBUTING.md'  # shared as a whole file
START, END = re.compile(r'^<!-- shared: start ([a-z0-9-]+) -->$'), '<!-- shared: end -->'


# FIX(shared-rules-drift) T3BackEndServer#1002: a shared rule can't change in one repository alone.
# Depends on: the markers around each shared section, and shared-sections.json being the same in all five.
def sections(text):
    """{name: SHA-256} of the marked sections. Raises ValueError when the markers don't pair up."""
    found, name, lines = {}, None, []
    for number, line in enumerate(text.replace('\r\n', '\n').split('\n'), 1):
        start = START.match(line)
        if start or line == END:
            if bool(start) == (name is not None):
                raise ValueError(f'AGENTS.md line {number}: this shared marker has no partner.')
            if start:
                name, lines = start.group(1), []
                if name in found:
                    raise ValueError(f'AGENTS.md line {number}: "{name}" is marked twice.')
            else:
                found[name] = hashlib.sha256('\n'.join(lines).strip().encode('utf-8')).hexdigest()
                name = None
        elif 'shared: start' in line or 'shared: end' in line:
            raise ValueError(f'AGENTS.md line {number}: this shared marker is misspelt.')
        else:
            lines.append(line)
    if name is not None:
        raise ValueError(f'AGENTS.md: "{name}" has no end marker.')
    return found


def shared_text(root):
    """{name: SHA-256} of everything one checkout shares."""
    found = sections((root / 'AGENTS.md').read_text(encoding='utf-8'))
    if (root / PAGE).is_file():
        found[PAGE] = hashlib.sha256((root / PAGE).read_bytes().replace(b'\r\n', b'\n')).hexdigest()
    return found


def read(root):
    """(text hashes, recorded hashes) of one checkout."""
    return shared_text(root), json.loads((root / RECORD).read_text(encoding='utf-8'))


def differences(have, want, where):
    return [f'{where}: "{name}" ' + ('is missing.' if name not in have else 'isn\'t recorded.' if name not in want
                                     else 'differs.')
            for name in sorted(have.keys() | want.keys()) if have.get(name) != want.get(name)]


def problems(root, peers=()):
    text, record = read(root)
    found = differences(text, record, 'here')
    if not record:
        found.append(f'{RECORD} records no shared section.')
    for peer in peers:
        peer_text, peer_record = read(peer)
        found += differences(peer_record, record, f'{peer.name}/{RECORD}')
        found += differences(peer_text, peer_record, f'{peer.name}')
    return found


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--peer', type=Path, nargs='*', default=[], help='Other checkouts to compare with.')
    parser.add_argument('--write', action='store_true', help='Record the current text.')
    args = parser.parse_args(argv)
    try:
        if args.write:
            text = shared_text(root)
            (root / RECORD).write_text(json.dumps(text, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')
            print(f'Recorded {len(text)} shared sections. Make the same change in the other four repositories.')
            return 0
        found = problems(root, [peer.resolve() for peer in args.peer])
    except (OSError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    if found:
        print('Shared rules differ:', file=sys.stderr)
        print('\n'.join(f'  - {item}' for item in found), file=sys.stderr)
        print('A shared rule is changed in all five repositories, never in one. Put it back, or make the same change\n'
              'everywhere and run tools/check_shared_sections.py --write in each.', file=sys.stderr)
        return 1
    print(f'{len(read(root)[1])} shared sections match' + (f' in {len(args.peer) + 1} checkouts.' if args.peer else '.'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
