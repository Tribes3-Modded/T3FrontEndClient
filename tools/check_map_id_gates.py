"""Check tracked scripts for gameplay decisions tied to map IDs or names."""
import argparse
from pathlib import Path
import re
from subprocess import CalledProcessError
import sys

if __package__:
    from .check_fix_registry import tracked_files
else:
    from check_fix_registry import tracked_files


ROOT = Path(__file__).resolve().parents[1]
SCANNED_SUFFIXES = {'.lua', '.py', '.pyw', '.ps1', '.sh'}
# Skip quoted text when finding a comment. Lua uses #players for the length of a list.
QUOTE_OR_COMMENT = re.compile(
    r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?P<comment>^\s*(?:--|#|//)|\s--|\s#\s)''')


def without_notes(line):
    if '#' not in line and '--' not in line and '//' not in line:
        return line
    for match in QUOTE_OR_COMMENT.finditer(line):
        if match['comment']:
            return line[:match.start()]
    return line


# FIX(map-id-gates) #602
# Depends on: tracked Starter scripts, embedded Lua and unittest discovery.
# Map Tool accepts numbered drafts and author keys for T1, T2, TV and TA.
# A Lua condition may also join two literals, e.g. 'AB_' .. 'Arx_TA'.
AUTHOR_ID = r'''[A-Z]{1,3}_(?:['"]\s*(?:\.\.|\+)\s*['"])?[A-Za-z0-9_]+_T[12VA]'''
MAP_ID = rf'''['"](?:DraftT[12VA]\d+|{AUTHOR_ID})['"]'''
COMPARE = re.compile(rf'''(?:==|~=|!=)\s*{MAP_ID}|{MAP_ID}\s*(?:==|~=|!=)''', re.I)
IDENTITY = (
    r'''(?:\b(?:map(?:_?id|_?name)?|(?<!\.)id|(?:descriptor|definition|map)\.(?:id|name))\b'''
    r'''|\[\s*['"]map_?(?:id|name)['"]\s*\]'''
    r'''|\.get\(\s*['"]map_?(?:id|name)['"](?:\s*,\s*(?:None|''|""))?\s*\))'''
    r'''(?:\s*[.:](?:casefold|lower|upper|strip)\(\s*\))*''')
# A prefix or suffix may follow other string literals in a tuple.
TUPLE_HEAD = r'''(?:\(\s*(?:['"][^'"\n]*['"]\s*,\s*)*)?'''
AUTHOR_PREFIX = re.compile(
    rf'''(?:{IDENTITY}\s*[.:](?:startswith|find|match)\s*\(\s*'''
    rf'''|string\.(?:find|match)\s*\(\s*{IDENTITY}\s*,\s*)'''
    rf'''{TUPLE_HEAD}['"]\^?(?:[A-Z]{{1,3}}_|DraftT[12VA])''', re.I)
LITERAL_ID = re.compile(MAP_ID, re.I)
AFFIX = re.compile(rf'''(?:startswith|endswith)\s*\(\s*{TUPLE_HEAD}['"](?:Draft|DMW_|_T[12VA]['"])''', re.I)
PATTERN = re.compile(r'''['"][^'"\n]*(?:\^(?:Draft|DMW_)|_T[12VA](?:%d[*+]?|\\d[*+]?)?\$)[^'"\n]*['"]''', re.I)
SEARCH = re.compile(rf'''(?:find|match|search|fullmatch)\s*\(\s*r?['"](?:DraftT[12VA]|{AUTHOR_ID})''', re.I)


# Direct comparisons of Python slices and Lua substrings can hide the same gates.
# Keep these limited to map fields and literal edges, never arbitrary asset names.
EDGE = r'''['"](?:Draft(?:T[12VA])?|[A-Z]{1,3}_|_T[12VA])['"]'''
LUA_EDGE = r'''(?:1\s*,\s*[1-9]\d?|-\s*[1-9]\d?)'''
SLICE = (
    rf'''(?:{IDENTITY}\s*\[\s*(?:0?\s*:\s*[1-9]\d?|-\s*[1-9]\d?\s*:)\s*\]'''
    rf'''|{IDENTITY}\s*:sub\s*\(\s*{LUA_EDGE}\s*\)'''
    rf'''|\bstring\.sub\s*\(\s*{IDENTITY}\s*,\s*{LUA_EDGE}\s*\))''')


def grouped(value):
    """Allow one grouping pair, without treating a function call or tuple as grouping."""
    return rf'(?:{value}|(?<![\w.])\(\s*{value}\s*\))'


GROUPED_ID = rf'(?<![\w.])\(\s*{MAP_ID}\s*\)'
NORMALIZED_ID = rf'{MAP_ID}\s*[.:](?:casefold|lower|upper|strip)\(\s*\)'
ID_COMPARE = re.compile(
    rf'{grouped(IDENTITY)}\s*[=~!]=\s*{GROUPED_ID}|'
    rf'(?:{GROUPED_ID}|{NORMALIZED_ID})\s*[=~!]=\s*{grouped(IDENTITY)}', re.I)
EDGE_COMPARE = re.compile(
    rf'{grouped(SLICE)}\s*[=~!]=\s*{grouped(EDGE)}|{grouped(EDGE)}\s*[=~!]=\s*{grouped(SLICE)}', re.I)
MEMBERSHIP = re.compile(
    rf'(?P<loop>\bfor\s+)?(?:(?P<slice>{grouped(SLICE)})|{IDENTITY})'
    rf'\s+(?:not\s+)?in\s*[\[({{](?P<items>[^)\]}}]*)', re.I)
# Accept simple leading values. A comma inside a lookup or function argument must not
# make its next key or argument look like another element of the outer collection.
EDGE_ITEM = re.compile(rf'''^(?:\s*(?:[\w.]+|'[^'\n]*'|"[^"\n]*")\s*,)*\s*{EDGE}\s*(?=,|$)''', re.I)


def gates(text):
    """Report source lines with map predicates, including those in embedded Lua."""
    lines = text.splitlines()
    # Keep line numbers while allowing a comment between a predicate and its arguments.
    source = '\n'.join(without_notes(line) for line in lines)
    starts = {match.start() for pattern in (AFFIX, PATTERN, SEARCH, COMPARE, AUTHOR_PREFIX, ID_COMPARE, EDGE_COMPARE)
              for match in pattern.finditer(source)}
    for match in MEMBERSHIP.finditer(source):
        # A catalog loop uses the same spelling as a membership check.
        literal = EDGE_ITEM if match['slice'] else LITERAL_ID
        if not match['loop'] and literal.search(match['items']):
            starts.add(match.start())
    numbers = {source.count('\n', 0, offset) + 1 for offset in starts}
    return [(n, lines[n - 1].strip()) for n in sorted(numbers)]


def scan():
    """Check the working copy of each tracked script, including this checker."""
    checked = 0
    findings = []
    for name in tracked_files(ROOT):
        path = ROOT / name
        if path.suffix not in SCANNED_SUFFIXES or path.name.startswith('test_'):
            continue
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError) as error:
            findings.append(f'{name}: cannot read source: {error}')
            continue
        checked += 1
        findings.extend(f'{name}:{number}: {line}' for number, line in gates(text))
    if not checked:
        findings.append('No tracked source scripts were checked.')
    return checked, findings


def main(argv=None):
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        checked, findings = scan()
    except (OSError, CalledProcessError) as error:
        print(f'Cannot list tracked sources: {error}', file=sys.stderr)
        return 1
    for finding in findings:
        print(finding, file=sys.stderr)
    print(f'Tracked scripts checked: {checked}. Problems: {len(findings)}.')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main())
