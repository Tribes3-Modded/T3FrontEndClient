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
PATTERN = re.compile(r'''['"][^'"\n]*(?:\^Draft|\^DMW_|_T[12VA](?:%d[*+]?|\\d[*+]?)?\$)[^'"\n]*['"]''', re.I)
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

    def test_grouped_ids_and_edge_membership_are_caught(self):
        for snippet in ("if map_id[:4] in ('DMW_', 'ABC_'):",
                        "if map_id[-3:] not in {'_T2', '_TA'}:",
                        "if row.map_id.lower()[0:3] in [other, 'ab_']:",
                        "if (definition.name[-3:]) in (\n  # conversions\n  '_TV',\n):",
                        "if row.get('map_id', '')[:7] in ('DraftT1',):",
                        "if map_id == ('DMW_Katabatic_TA'):",
                        "if ('DraftTV003') ~= descriptor.name then",
                        "if (map_id) == ('DMW_Katabatic_TA'):",
                        "if 'DMW_Katabatic_TA'.lower() == map_id.lower():",
                        "if (map_id:sub(-3)) == '_T2' then",
                        "if ('AB_') == (string.sub(id, 1, 3)) then",
                        "if (definition.id[:4]) != ('ABC_'):"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates('\n' + snippet), [(2, snippet.splitlines()[0])])

    def test_ordinary_values_and_catalog_keys_are_allowed(self):
        for snippet in ("if actor.name[:3] in ('BP_', 'SM_'):",
                        "if actor.id[-3:] in ['_T1', '_T2']:",
                        "if (string.sub(actor.id, 1, 3)) == 'BP_' then",
                        "if map_id[-3:] in ('png', 'dds'):",
                        "if map_id[-3:] in (formats['_T2'],):",
                        "if map_id[:3] in (key('AB_'),):",
                        "if map_id[:3] in (key(kind, 'AB_'),):",
                        "if map_id[:3] in (catalog['AB_', 'CD_'],):",
                        "if map_id in ('AB_', '_TA'):",
                        "if map_id == ('DMW_Katabatic_TA', 'AB_Arx_TA'):",
                        "if map_id == catalog['DMW_Katabatic_TA']:",
                        "if lookup('DMW_Katabatic_TA') == map_id:",
                        "if format(map_id[-3:]) == '_T2':",
                        "if map_id[:4] in (current,):  # 'DMW_'",
                        "for map_id in ('DMW_Katabatic_TA',):",
                        "keys = ('DMW_', 'ABC_')",
                        "if (map_id[:4]) == expected:"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates(snippet), [])

    def test_map_edge_comparisons_are_caught(self):
        for snippet in ("if map_id[:7] == 'DraftT2':",
                        "if row.map_name.lower()[0:3] != 'ab_':",
                        "if '_TA' == definition.id[-3:]:",
                        "if descriptor.name:sub(-3)=='_TA' then",
                        "if string.sub(id, 1, 3)=='AB_' then",
                        "if 'Draft' ~= map.id:sub(1, 5) then"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates(snippet), [(1, snippet)])
        for snippet in ("if actor.name[:3] == 'BP_':",
                        "if string.sub(actor.id, 1, 3)=='SM_' then",
                        "prefix = map_id[:3]",
                        "if map_id[:3] == expected:",
                        "-- if id:sub(-3)=='_TA' then"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates(snippet), [])

    def test_split_and_normalized_predicates_are_caught(self):
        for snippet in ("if #players > 0 and id == 'AW_Arx_TA' then",
                        "if label == '--map' and definition.name in {'Q_Arx_TA'}:",
                        "if map_id in (\n    'DMW_Raindance_T2',\n):",
                        "if map_id.casefold() in {'dmw_raindance_t2'}:",
                        "if row.map_id.lower().startswith('aw_'):",
                        "if row.get('mapId', '').strip().upper() in {'XYZ_ARX_TA'}:",
                        "if map_id.startswith(('other', 'AW_')):",
                        "if map_id.endswith(('other', '_TV')):",
                        "if descriptor.name ==\n    'AW_Firestorm_T2' then",
                        "if string.find(\n  id, '^AW_') then",
                        "if id:match(\n  -- previous keys\n  '^ABC_') then",
                        "if definition.id not in {\n    'DraftTV003',\n}:",
                        "if row.map_id.startswith(\n    ('ABC_', 'Q_')):",
                        "if map_id:lower():find('^q_') then",
                        "if string.match(id, 'DraftT2%d+') then",
                        "if 'AB_' ..\n   'Arx_TA' == id then"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates('\n' + snippet), [(2, snippet.splitlines()[0])])

    def test_catalog_data_and_unrelated_prefixes_are_allowed(self):
        for snippet in ("if map_id in (  # was 'DMW_Arx_TA'\n  current,\n):",
                        "local x = 1 -- if id:match('^AW_') then",
                        "parser.add_argument('--map', default='DraftT2055')",
                        "defaults = ('DraftT2055', 'AW_Trident_TA')",
                        "for map_id in (\n  'DraftT2055',\n  'ABC_Ruins_TA',\n):",
                        "if map_id in (\n    # 'AW_Old_T2',\n    expected,\n):",
                        "if map_id in (active,):  # 'AW_Old_T2'",
                        "if row.map_id.lower() in catalog:",
                        "if actor.name.lower().startswith(('SM_', 'BP_')):",
                        "if actor.id.startswith(\n    ('BP_', 'SM_')):",
                        "if definition.id ==\n  expected then",
                        "if map_id in (None, ''):\n    default = 'ABC_Ruins_TA'"):
            with self.subTest(snippet=snippet):
                self.assertEqual(gates(snippet), [])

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
