"""Check every /Script/ member path in the Starter's Lua against the retail build's names (T3BackEndServer#740).

A path such as ``/Script/Engine.Pawn:GetPawnViewLocation`` is looked up by name in the running game. When the retail
build has no such function or property, the lookup fails in a match, and an offline stub that has it hides that.
``retail_native_names.json`` holds the paths this repository uses that were checked against the retail build; it is
written from the full name list kept in T3BackEndServer (tools/retail_names.py there), never by hand. This check fails
when the Lua names a path that is not on the list or one known to be missing from retail.

  python tools/check_native_names.py      (CI and the unit tests)
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMES = ROOT / 'retail_native_names.json'

# FIX(native-names-checked) T3BackEndServer#740: every native path the Lua names must be on the list of paths checked
# against the retail build, so an offline stub that answers a path the game lacks can't hide it again.
# Depends on: retail_native_names.json being written only from the backend's checked name list, and the Lua naming native members
# as '/Script/<Module>.<Class>:<Member>' literals, prefix variables, name loops or listed run-time sites.

PATH = r'/Script/[A-Za-z0-9_]+\.[A-Za-z0-9_]+:'
QUOTE = r'''['"]'''
FULL = re.compile(QUOTE + r'[^\'"\n]*?(' + PATH + r'[A-Za-z0-9_]+)' + QUOTE)
PREFIX_VAR = re.compile(r'\blocal\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*' + QUOTE + r'(' + PATH + r')' + QUOTE)
JOINED = r'\s*\.\.\s*([A-Za-z_][A-Za-z0-9_.]*(?:\[[^\]]*\])?|' + QUOTE + r'[^\'"\n]*' + QUOTE + r')'
LITERAL_JOIN = re.compile(QUOTE + r'[^\'"\n]*?(' + PATH + r')' + QUOTE + JOINED)
ASSIGN = re.compile(r'(?:^|[;\s])(?:local\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)')
FOR_NAMES = re.compile(r'\bfor\s+_\s*,\s*([A-Za-z_][A-Za-z0-9_]*)\s+in\s+ipairs\s*\(\s*\{([^{}]*)\}\s*\)')
NAME_ITEM = re.compile(QUOTE + r'([A-Za-z0-9_]+)' + QUOTE)
PARAMS = re.compile(r'\bfunction\b[^(]*\(([^)]*)\)')


def lua_files(root=ROOT):
    """Tracked Lua files, or every Lua file outside .git when git is not available."""
    try:
        out = subprocess.run(['git', '-C', str(root), 'ls-files', '*.lua'], capture_output=True, text=True,
                             check=True).stdout.split()
        return [root / f for f in out]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in root.rglob('*.lua') if '.git' not in p.parts]


def collect_text(name, text):
    """(paths, dynamic) for one file: paths maps each resolved path to its lines; dynamic lists joins left open."""
    paths, dynamic = {}, []
    lines = text.splitlines()
    prefixes = {}
    for number, line in enumerate(lines, 1):
        code = line  # comments count too: a quoted path in a comment is checked like code
        for m in ASSIGN.finditer(code):
            prefixes.pop(m.group(1), None)  # a reassigned name no longer holds its prefix
        for m in PARAMS.finditer(code):  # a function parameter of the same name hides the prefix
            for param in re.findall(r'[A-Za-z_][A-Za-z0-9_]*', m.group(1)):
                prefixes.pop(param, None)
        for m in PREFIX_VAR.finditer(code):
            prefixes[m.group(1)] = m.group(2)
        found = []
        for m in FULL.finditer(code):
            found.append(m.group(1))
        joins = [(m.group(1), m.group(2).strip()) for m in LITERAL_JOIN.finditer(code)]
        for var, prefix in prefixes.items():
            for m in re.finditer(r'\b' + re.escape(var) + JOINED, code):
                joins.append((prefix, m.group(1).strip()))
        for prefix, rest in joins:
            const = re.fullmatch(QUOTE + r'([A-Za-z0-9_]+)' + QUOTE, rest)
            if const:
                found.append(prefix + const.group(1))
                continue
            ident = re.match(r'[A-Za-z_][A-Za-z0-9_]*$', rest)
            names = None
            if ident:
                for back in range(number - 1, max(0, number - 8), -1):
                    loop = FOR_NAMES.search(lines[back - 1])
                    if loop and loop.group(1) == rest:
                        names = NAME_ITEM.findall(loop.group(2))
                        break
            if names:
                found.extend(prefix + n for n in names)
            elif re.match(QUOTE, rest):
                continue  # a prefix joined to more text is an object path, not a member
            else:
                dynamic.append(f'{name}: {prefix}..{rest}')
        for path in found:
            paths.setdefault(path, []).append(f'{name}:{number}')
    return paths, dynamic


def collect(root=ROOT):
    paths, dynamic = {}, []
    for file in lua_files(root):
        name = file.relative_to(root).as_posix()
        got, open_ = collect_text(name, file.read_text(encoding='utf-8', errors='replace'))
        for path, where in got.items():
            paths.setdefault(path, []).extend(where)
        dynamic.extend(open_)
    return paths, dynamic


def load_names(path=NAMES):
    return json.loads(path.read_text(encoding='utf-8'))


def expand(paths, dynamic, names):
    """Add the names each listed run-time site can take, so they are checked like the others."""
    paths = {k: list(v) for k, v in paths.items()}
    for site, entry in names['built_at_run_time'].items():
        if site in dynamic:
            prefix = site.split(': ', 1)[1].split('..', 1)[0]
            for name in entry['names']:
                paths.setdefault(prefix + name, []).append(site.split(': ', 1)[0])
    return paths


def problems(paths, dynamic, names):
    """Every way the Lua and the names list disagree, as text lines (empty when they agree)."""
    out = []
    listed, refused, open_ok = names['paths'], names['refused'], names['built_at_run_time']
    paths = expand(paths, dynamic, names)
    for path, where in sorted(paths.items()):
        if path in refused:
            out.append(f'{path} is not in the retail build ({refused[path]}); used at {", ".join(where[:3])}')
        elif path not in listed:
            out.append(f'{path} has not been checked against the retail build; used at {", ".join(where[:3])}. '
                       'Check it with T3BackEndServer tools/retail_names.py and add it here')
    for site in sorted(set(dynamic)):
        if site not in open_ok:
            out.append(f'{site} builds a native path at run time: list it under built_at_run_time with the names '
                       'it can take, each checked against the retail build')
    for site in sorted(set(open_ok) - set(dynamic)):
        out.append(f'{site} is listed under built_at_run_time but no longer in the Lua: remove it')
    for path in sorted(set(listed) & set(refused)):
        out.append(f'{path} is both listed and refused')
    return out


def main(argv=None):
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    paths, dynamic = collect()
    found = problems(paths, dynamic, load_names())
    for line in found:
        print(line)
    print(f'{len(paths)} native paths, {len(found)} problems')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
