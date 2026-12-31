"""Keep confirmed client fixes from being silently undone (#579; backend T3BackEndServer#801 after #800).

regression_guards/fixes.json lists each confirmed fix: its issues, the files that carry its ``FIX(<id>)`` comment, what
it depends on, and the guard tests that fail if it is removed or its dependency changes. This check fails when:

- an entry's file is missing or no longer carries its ``FIX(<id>)`` comment;
- that comment has no ``Depends on:`` line in the same comment block;
- a guard test named by an entry no longer exists;
- an entry has no guard test and does not say why under ``gap``;
- a fix marked ``"must_stay_active": true`` has fewer than two guard tests (``"exploit": true`` is the older spelling
  and counts the same). A ``gap`` never excuses it;
- a ``FIX(<id>)`` comment in a tracked file has no registry entry.

Before a broad change (one switch that affects many classes, maps or systems), list what depends on it:

    python tools/check_fix_registry.py depends minimap
    python tools/check_fix_registry.py depends map-data-not-id

This is the client copy of T3BackEndServer's tools/check_fix_registry.py. Keep the two in step. Lua inside Python
strings (client_entry.py) is marked with Lua's ``--`` comments, which the checker reads in any scanned file.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Path('regression_guards/fixes.json')
MARKER = re.compile(r'(?:--|#|//)\s*FIX\(([a-z0-9-]+)\)')
COMMENT = re.compile(r'^\s*(?:--|#|//)')
ID = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
MARKED_MIN_GUARDS = 2  # for a fix that must always stay active
# The client's Lua and Python, the Starter's .pyw entry points and its shell and PowerShell scripts.
SCANNED_SUFFIXES = {'.lua', '.py', '.pyw', '.ps1', '.sh', '.js', '.ts'}
# This checker and its test spell the marker out on purpose.
SKIP_FILES = {'tools/check_fix_registry.py', 'test_fix_registry.py'}


def load(root=ROOT):
    return json.loads((root / REGISTRY).read_text(encoding='utf-8'))


def stays_active(entry):
    """The fix must always stay active. "exploit" is the older spelling of the same mark."""
    return entry.get('must_stay_active') is True or entry.get('exploit') is True


def tracked_files(root=ROOT):
    output = subprocess.run(['git', 'ls-files', '-z'], cwd=root, capture_output=True, check=True).stdout
    return [name for name in output.decode('utf-8').split('\0') if name]


def comment_block(lines, index):
    """The contiguous comment lines around lines[index]."""
    start = index
    while start > 0 and COMMENT.match(lines[start - 1]):
        start -= 1
    end = index
    while end + 1 < len(lines) and COMMENT.match(lines[end + 1]):
        end += 1
    return lines[start:end + 1]


def test_exists(root, guard, trees=None):
    parts = guard.split('.')
    if len(parts) != 3:
        return False
    module, cls, method = parts
    path = root / f'{module}.py'
    if not path.is_file():
        return False
    if trees is None:
        trees = {}
    if path not in trees:
        trees[path] = ast.parse(path.read_text(encoding='utf-8'))
    tree = trees[path]
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            names = {item.name for item in node.body if isinstance(item, ast.FunctionDef)}
            if method in names:
                return True
            # Inherited tests (a subclass rerunning its base's tests) count too.
            for base in node.bases:
                if isinstance(base, ast.Name) and test_exists(root, f'{module}.{base.id}.{method}', trees):
                    return True
    return False


# FIX(dedicated-source-checks) #1024
# Depends on: a fresh source index on each check so later edits are visible.
def check(root=ROOT, files=None):
    errors, notes = [], []
    data = load(root)
    entries = data.get('fixes')
    if not isinstance(entries, list) or not entries:
        return ['regression_guards/fixes.json has no fixes list.'], notes
    known = set()
    trees, sources = {}, {}
    for entry in entries:
        fix = entry.get('id', '')
        if not ID.match(fix) or fix in known:
            errors.append(f'Fix id {fix!r} is missing, malformed or repeated.')
            continue
        known.add(fix)
        for key in ('summary', 'depends_on', 'code', 'in_game'):
            if not entry.get(key):
                errors.append(f'{fix}: {key} is empty.')
        for name in entry.get('code', []):
            path = root / name
            if not path.is_file():
                errors.append(f'{fix}: {name} does not exist.')
                continue
            if path not in sources:
                lines = path.read_text(encoding='utf-8').splitlines()
                refs = {}
                for i, line in enumerate(lines):
                    m = MARKER.search(line)
                    if m:
                        refs.setdefault(m.group(1), []).append(i)
                sources[path] = (lines, refs)
            lines, refs = sources[path]
            hits = refs.get(fix, [])
            if not hits:
                errors.append(f'{fix}: {name} has no FIX({fix}) comment. Was the fix removed or moved?')
            for i in hits:
                if not any('Depends on:' in line for line in comment_block(lines, i)):
                    errors.append(f'{fix}: the FIX({fix}) comment in {name}:{i + 1} has no "Depends on:" line.')
        guards = entry.get('guards', [])
        for mark in ('must_stay_active', 'exploit'):
            if not isinstance(entry.get(mark, False), bool):
                errors.append(f'{fix}: {mark} must be true or false.')
        if stays_active(entry) and len(guards) < MARKED_MIN_GUARDS:
            errors.append(f'{fix}: a must-stay-active fix needs at least {MARKED_MIN_GUARDS} guard tests; it has {len(guards)}.')
        if not guards and not entry.get('gap'):
            errors.append(f'{fix}: no guard test, and no gap saying why.')
        if not guards and entry.get('gap'):
            notes.append(f'{fix}: no guard test yet ({entry["gap"]})')
        for guard in guards:
            if not test_exists(root, guard, trees):
                errors.append(f'{fix}: guard test {guard} does not exist.')
    for name in files if files is not None else tracked_files(root):
        if name in SKIP_FILES or Path(name).suffix not in SCANNED_SUFFIXES:
            continue
        path = root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            m = MARKER.search(line)
            if m and m.group(1) not in known:
                errors.append(f'{name}:{number}: FIX({m.group(1)}) has no entry in regression_guards/fixes.json.')
    return errors, notes


def depends(term, root=ROOT):
    term = term.lower()
    rows = []
    for entry in load(root)['fixes']:
        text = ' '.join([entry['id'], entry['summary'], *entry['depends_on'], *entry['code']]).lower()
        if term in text:
            rows.append(entry)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = parser.add_subparsers(dest='command')
    sub.add_parser('check', help='Validate the registry against the code and tests (default).')
    find = sub.add_parser('depends', help='List the fixes whose code, summary or dependencies mention a term.')
    find.add_argument('term')
    args = parser.parse_args(argv)
    if args.command == 'depends':
        rows = depends(args.term)
        for entry in rows:
            issues = ' '.join(f'#{n}' for n in entry['issues'])
            marker = ' [MUST STAY ACTIVE]' if stays_active(entry) else ''
            print(f"{entry['id']} {issues}{marker}: {entry['summary']}")
            for item in entry['depends_on']:
                print(f'  depends on: {item}')
            print(f"  code: {', '.join(entry['code'])}")
        print(f'{len(rows)} fixes mention {args.term!r}. List them in the pull request and check each in game.')
        return 0
    errors, notes = check()
    for note in notes:
        print(f'note: {note}')
    for error in errors:
        print(f'error: {error}', file=sys.stderr)
    if errors:
        print('Fix registry check failed. See regression_guards/fixes.json and AGENTS.md, "Protect confirmed fixes".',
              file=sys.stderr)
        return 1
    print(f"{len(load()['fixes'])} confirmed fixes checked against their code and guard tests.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
