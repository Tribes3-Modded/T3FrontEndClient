"""Text we write is stored in Git with LF, whatever a contributor's own Git settings are (T3BackEndServer#1003).

.gitattributes says which files are text. A file it marks "-text" keeps its exact bytes, because it is shipped as it
came or checked by its hash. This file is the same in all five repositories.

  python tools/check_line_endings.py
"""
from pathlib import Path
import subprocess
import sys


# FIX(line-endings) T3BackEndServer#1003: a text file stored with CRLF shows up as changed on every line later.
# Depends on: .gitattributes marking our text as text, and `git ls-files --eol` naming the stored line endings.
def problems(root):
    listing = subprocess.run(['git', '-C', str(root), 'ls-files', '--eol', '-z'], capture_output=True, check=True).stdout
    found = []
    for row in filter(None, listing.decode('utf-8').split('\0')):
        state, name = row.split('\t', 1)
        stored, attributes = state.split()[0], state.split('attr/', 1)[1].split()
        if stored in ('i/crlf', 'i/mixed') and '-text' not in attributes:
            found.append(name)
    return found


def main(root=Path(__file__).resolve().parents[1]):
    found = problems(root)
    if not found:
        print('Every text file is stored with LF.')
        return 0
    print('Stored with CRLF or mixed line endings:', *(f'  - {name}' for name in found), sep='\n', file=sys.stderr)
    print('Run `git add --renormalize .` and commit. If a file must keep its exact bytes, mark it "-text" in '
          '.gitattributes and say why there.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
