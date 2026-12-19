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

# FIX(map-id-gates) #602
# Depends on: tracked Starter scripts, embedded Lua and unittest discovery.
# Map Tool accepts numbered drafts and author keys for T1, T2, TV and TA.
# A Lua condition may also join two literals, e.g. 'AB_' .. 'Arx_TA'.
AUTHOR_ID = r'''[A-Z]{1,3}_(?:['"]\s*(?:\.\.|\+)\s*['"])?[A-Za-z0-9_]+_T[12VA]'''
MAP_ID = rf'''['"](?:DraftT[12VA]\d+|{AUTHOR_ID})['"]'''
COMPARE = re.compile(rf'''(?:==|~=|!=)\s*{MAP_ID}|{MAP_ID}\s*(?:==|~=|!=)''', re.I)
IDENTITY = (
    r'''(?:\b(?:map(?:_?id|_?name)?|(?<!\.)id|(?:descriptor|map)\.(?:id|name))\b'''
    r'''|(?:\[|\.get\()\s*['"]map_?(?:id|name)['"]\s*[\])])''')
AUTHOR_PREFIX = re.compile(
    rf'''(?:{IDENTITY}\s*[.:](?:startswith|find|match)\s*\(\s*\(?\s*'''
    rf'''|string\.(?:find|match)\s*\(\s*{IDENTITY}\s*,\s*)['"]\^?[A-Z]{{1,3}}_''', re.I)
MEMBERSHIP = re.compile(
    rf'''{IDENTITY}\s+(?:not\s+)?in\s*[\[({{]([^)\]}}]*)''', re.I)
LITERAL_ID = re.compile(MAP_ID, re.I)
AFFIX = re.compile(r'''(?:startswith|endswith)\s*\(\s*\(?\s*['"](?:Draft|DMW_|_T[12VA]['"])''', re.I)
PATTERN = re.compile(r'''['"][^'"\n]*(?:\^Draft|DraftT[12VA]|\^DMW_|_T[12VA](?:%d[*+]?|\\d[*+]?)?\$)[^'"\n]*['"]''', re.I)
SEARCH = re.compile(rf'''(?:find|match|search|fullmatch)\s*\(\s*r?['"](?:DraftT[12VA]|{AUTHOR_ID})''', re.I)


def is_gate(line):
    if any(pattern.search(line) for pattern in (AFFIX, PATTERN, SEARCH, COMPARE, AUTHOR_PREFIX)):
        return True
    for match in MEMBERSHIP.finditer(line):
        # Allow catalog iteration such as 'for map_id in (...)'.
        if not re.search(r'\bfor\s+$', line[:match.start()]) and LITERAL_ID.search(match[1]):
            return True
    return False


def gates(text):
    """(line number, line) for each map-id gate outside a comment line."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if COMMENT.match(line):
            continue
        if is_gate(line):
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

    def test_author_keys_and_literal_membership_are_caught(self):
        for line in ("if row.map_id == 'DMW_Katabatic_T2' then",
                     "if 'DMW_Katabatic_T2' ~= id then",
                     "if descriptor.name.startswith('ABC_'):",
                     "if map_id:match('^AW_') then",
                     "if id:match('^AB_') then",
                     "if string.find(map_id,'^ABC_') then",
                     "if re.fullmatch('ABC_Ruins_TA', map_name):",
                     "if level.name == 'DMW_Katabatic_T2':",
                     "if map_id in ('DMW_Katabatic_T2', 'DMW_BellaOmega_TA'):",
                     "if row.map_id not in {'Drydock', 'Q_TWLMinotaur_T2'}:",
                     "if row['map_id'] in ('DMW_Katabatic_T2',):",
                     "if row.get('map_id') in {'DMW_Katabatic_T2'}:",
                     "if map_id.startswith(('AW_', 'AA_')):",
                     "if map_id not in {'AW_Alpine_T1'}:",
                     "if descriptor.name in ['AB_River_TV']:",
                     "if id=='Q_Stonehenge2_TA' or descriptor.name~='DMW_TWLMinotaur_T2' then",
                     "if map_id=='DraftTV003' then",
                     "if name.endswith('_TV'):",
                     "if id:match('_TV$') then",
                     "if map_id=='AB_'..'Arx_TA' then"):
            with self.subTest(line=line):
                self.assertEqual(list(gates('\n' + line)), [(2, line)])

    def test_author_key_data_is_allowed(self):
        for line in ("defaults = ('DMW_Confusco_T2', 'ABC_Ruins_TA')",
                     "for map_id in ('AB_River_TV', 'ABC_Ruins_TA'):",
                     "parser.add_argument('--map', default='DMW_SCNormal_T2')",
                     "if row.map_id in supported_ids:",
                     "if map_id in ('', None):",
                     "if actor.name.startswith('BP_'):",
                     "if actor.id.startswith('BP_'):",
                     "if actor['name'].startswith(('BP_', 'SM_')):",
                     "if row.get('map_id') in catalog:",
                     "if string.find(object_path, '^BP_') then",
                     "if descriptor.name == row.name then",
                     "# if row.map_id in {'DMW_Confusco_T2'}:"):
            with self.subTest(line=line):
                self.assertEqual(list(gates(line)), [])


if __name__ == '__main__':
    unittest.main()
