"""Compile every tracked Lua file, without running it (T3BackEndServer#1002).

    python tools/check_lua_syntax.py            all tracked .lua files
    python tools/check_lua_syntax.py a.lua ...  only these

The game's script loader (UE4SS) contains Lua 5.4, so the files are compiled as 5.4. This finds a syntax error, not
wrong behaviour. A @@NAME@@ mark that a build fills in counts as a value, or as nothing when it has a line
to itself, where the build pastes a whole file. The file is the same in T3BackEndServer, T3FrontEndClient,
Tribes3MapTool and T3DevKit. It needs lupa: python -m pip install -r requirements-dev.txt
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASTED = re.compile(rb'^[ \t]*@@[A-Z0-9_]+@@[ \t\r]*$', re.M)
PLACEHOLDER = re.compile(rb'@@[A-Z0-9_]+@@')


# FIX(lua-syntax-check) T3BackEndServer#1002: a Lua file that doesn't compile never reaches a match.
# Depends on: lupa's Lua 5.4 matching the game's script loader, and a build mark on a line of its own being a pasted file.
def compiler():
    """A function (source, name) -> error text, or None when the source compiles."""
    from lupa.lua54 import LuaRuntime
    load = LuaRuntime(encoding=None).eval(b'function(source, name) local _, e = load(source, name, "t") return e end')

    def problem(source, name):
        source = PLACEHOLDER.sub(b'nil', PASTED.sub(b'', source.removeprefix(b'\xef\xbb\xbf')))
        error = load(source, b'@' + name.encode('utf-8'))
        return error.decode('utf-8', 'replace') if error else None
    return problem


def tracked(root):
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '*.lua'], capture_output=True, check=True).stdout
    return [name for name in listed.decode('utf-8').split('\0') if name and (root / name).is_file()]


def main(argv=None, root=ROOT):
    names = list(sys.argv[1:] if argv is None else argv) or tracked(root)
    try:
        problem = compiler()
    except ImportError as error:
        print(f'error: {error}. Run: python -m pip install -r requirements-dev.txt', file=sys.stderr)
        return 1
    if not names:
        print('error: no Lua file found, so nothing was checked.', file=sys.stderr)
        return 1
    found = [error for name in names if (error := problem((root / name).read_bytes(), name))]
    for error in found:
        print(f'error: {error}', file=sys.stderr)
    if found:
        return 1
    print(f'{len(names)} Lua files compile.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
