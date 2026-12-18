"""No client code decides a map's behaviour from its id or name (#579).

T2 emergency lighting and turret counts were gated on ids matching ``^DraftT2%d%d%d$``. When the Map Tool's
maps moved to author-key ids (DMW_Katabatic_T2, Dec 9), every renamed map silently lost both (#577), and the
Map Tool's minimap turrets broke the same way (Tribes3MapTool#57). Decide from the map's own data instead, such as
its editor_layout, descriptor or map.json. This test fails on new source code that matches map ids or names.
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCANNED_SUFFIXES = {'.lua', '.py', '.pyw', '.ps1', '.sh'}
COMMENT = re.compile(r'^\s*(?:--|#|//)')
# A string literal that is a pattern on a map id or name: ^Draft..., DraftT2/T1/TA, ^DMW_ (author keys), or an
# anchored _T2$ / _TA$ suffix.
PATTERN = re.compile(r"""['"][^'"\n]*(?:\^Draft|Draft(?:T[12]|TA)|\^DMW_|_T(?:[12]|A)(?:%d[*+]?|\\d[*+]?)?\$)[^'"\n]*['"]""")
# Prefix and suffix tests on an id or name.
AFFIX = re.compile(r"""(?:startswith|endswith)\(\s*\(?\s*['"](?:Draft|DMW_|_T[12A]['"])""")


def gates(text):
    """(line number, line) for each map-id gate outside a comment line."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if COMMENT.match(line):
            continue
        if PATTERN.search(line) or AFFIX.search(line):
            found.append((number, line.strip()))
    return found


def source_files():
    names = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True).stdout
    for name in names.decode('utf-8').split('\0'):
        path = Path(name)
        if not name or path.suffix not in SCANNED_SUFFIXES or path.name.startswith('test_'):
            continue
        yield name


class MapIdGateTest(unittest.TestCase):
    def test_no_client_code_gates_on_map_ids_or_names(self):
        found = []
        for name in source_files():
            path = ROOT / name
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                continue
            found += [f'{name}:{number}: {line}' for number, line in gates(text)]
        self.assertEqual(found, [], 'Decide from the map data, not its id or name (#577). See regression_guards/'
                                    'fixes.json, t2-lighting-from-map-data.')

    def test_the_patterns_that_caused_577_are_caught(self):
        for line in ("if id:match('^DraftT2%d%d%d$') then",
                     "local t2=id:find('DraftT2',1,true)",
                     "if re.match(r'^DraftTA\\d+$', map_id):",
                     "if name.startswith('Draft'):",
                     "if map_id.endswith('_T2'):",
                     "if id:match('_T2$') then",
                     "if id:match('^DMW_') then"):
            self.assertTrue(gates(line), line)

    def test_comments_and_data_reads_are_not_gates(self):
        for line in ("-- the old DraftT2NNN check (#577)",
                     "# ^DraftT2 ids were renamed on Dec 9",
                     "local layout=adapter.editor_layout",
                     "if editor.map_id==id and editor.package==row.package then",
                     "label = 'Katabatic T2'"):
            self.assertEqual(gates(line), [], line)


if __name__ == '__main__':
    unittest.main()
