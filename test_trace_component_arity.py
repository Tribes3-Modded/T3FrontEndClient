"""FIX(trace-component-arity) guard: every client Lua call to the retail K2_LineTraceComponent passes 9 arguments.

TribesRivals.exe's UE5 UPrimitiveComponent::K2_LineTraceComponent takes TraceStart, TraceEnd, bTraceComplex,
bShowTrace, bPersistentShowTrace and the HitLocation, HitNormal, BoneName and OutHit outs. UE4SS refuses any other
count ("UFunction expected 9 parameters, received 8"), which hid every #692 objective bar on test-v2026.12.21.008.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent
CALL = 'K2_LineTraceComponent'
ARITY = 9
# Known wrong calls with an open issue. Each must still be wrong; remove the entry with its fix.
# damnation_water.lua (#710) was fixed Dec 21.
KNOWN_BROKEN = {}


def strip_comments(text):
    """Blank Lua comments so commented-out calls and prose don't count; strings are kept."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith('--', i):
            long = re.match(r'--\[(=*)\[', text[i:])
            if long:
                end = text.find(']' + long.group(1) + ']', i)
                i = n if end < 0 else end + len(long.group(1)) + 2
            else:
                end = text.find('\n', i)
                i = n if end < 0 else end
            continue
        ch = text[i]
        if ch in '"\'':
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == '\\' else 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def argument_counts(text):
    """Top-level argument count of each `:K2_LineTraceComponent(` call in Lua source."""
    text = strip_comments(text)
    counts = []
    for match in re.finditer(r'[:.]' + CALL + r'\s*\(', text):
        depth, args, seen, i = 1, 0, False, match.end()
        while depth and i < len(text):
            ch = text[i]
            if ch in '"\'':
                j = i + 1
                while j < len(text) and text[j] != ch:
                    j += 2 if text[j] == '\\' else 1
                i, seen = j + 1, True
                continue
            if ch in '({[':
                depth += 1
            elif ch in ')}]':
                depth -= 1
            elif ch == ',' and depth == 1:
                args += 1
            if depth and not ch.isspace():
                seen = True
            i += 1
        counts.append(args + 1 if seen else 0)
    return counts


def calls():
    found = {}
    for path in sorted(ROOT.rglob('*.lua')):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(('.git/', '.venv/', 'node_modules/')):
            continue
        counts = argument_counts(path.read_text(encoding='utf-8', errors='replace'))
        if counts:
            found[rel] = counts
    return found


class TraceComponentArityTest(unittest.TestCase):
    def test_every_client_call_passes_nine_arguments(self):
        found = calls()
        self.assertIn('runtime-fixes/objective_bars.lua', found)
        wrong = {rel: counts for rel, counts in found.items()
                 if rel not in KNOWN_BROKEN and any(c != ARITY for c in counts)}
        self.assertEqual(wrong, {}, 'K2_LineTraceComponent takes 9 arguments in the retail UE5 build')

    def test_the_objective_bars_call_passes_nine(self):
        self.assertEqual(calls()['runtime-fixes/objective_bars.lua'], [ARITY])

    def test_the_water_call_passes_nine(self):
        self.assertEqual(calls()['lua/damnation_water.lua'], [ARITY])

    def test_known_exceptions_are_still_broken(self):
        found = calls()
        for rel, issue in KNOWN_BROKEN.items():
            with self.subTest(rel=rel, issue=issue):
                self.assertTrue(any(c != ARITY for c in found.get(rel, [])),
                                f'{rel} is fixed: remove it from KNOWN_BROKEN (#{issue})')

    def test_the_counter_catches_eight_and_reads_nested_tables(self):
        self.assertEqual(argument_counts('c:K2_LineTraceComponent(a,b,true,false,false,{},{},{})'), [8])
        self.assertEqual(argument_counts(
            'c:K2_LineTraceComponent({X=1,Y=2,Z=f(3,4)},b,true,false,false,out,{},{},hit)'), [9])
        self.assertEqual(argument_counts('-- c:K2_LineTraceComponent(a)\nx=",K2_LineTraceComponent("'), [])


if __name__ == '__main__':
    unittest.main()
