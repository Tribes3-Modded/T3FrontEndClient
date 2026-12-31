import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'tools'))
import check_fix_registry as registry  # noqa: E402


class RepositoryRegistryTest(unittest.TestCase):
    def test_every_confirmed_fix_still_has_its_code_comment_and_guard_tests(self):
        errors, _ = registry.check()
        self.assertEqual(errors, [])


class CheckerTest(unittest.TestCase):
    def test_registry_cache_is_per_check(self):
        from unittest.mock import patch
        entry = dict(self.entry, guards=['test_sample.Sample.test_guard', 'test_sample.Sample.test_kept'])
        with patch.object(registry.ast, 'parse', wraps=registry.ast.parse) as parse:
            self.assertEqual(self.run_check(entry), ([], []))
            self.assertEqual(parse.call_count, 1)
        (self.root / 'test_sample.py').write_text('class Sample: pass', encoding='utf-8')
        self.assertTrue(self.run_check(entry)[0])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'regression_guards').mkdir()
        (self.root / 'code.lua').write_text(
            'local a=1\n-- FIX(sample-fix) #1: what it does.\n-- Depends on: the thing it needs.\nlocal b=2\n',
            encoding='utf-8')
        (self.root / 'test_sample.py').write_text(
            'import unittest\nclass Base(unittest.TestCase):\n    def test_kept(self):\n        pass\n'
            'class Sample(Base):\n    def test_guard(self):\n        pass\n', encoding='utf-8')
        self.entry = {'id': 'sample-fix', 'issues': [1], 'summary': 'Sample.', 'code': ['code.lua'],
                      'depends_on': ['The thing it needs.'], 'guards': ['test_sample.Sample.test_guard'],
                      'in_game': 'pending'}

    def tearDown(self):
        self.temp.cleanup()

    def run_check(self, *entries):
        (self.root / registry.REGISTRY).write_text(json.dumps({'fixes': list(entries)}), encoding='utf-8')
        return registry.check(self.root, files=['code.lua', 'test_sample.py'])

    def test_a_complete_entry_passes(self):
        self.assertEqual(self.run_check(self.entry), ([], []))

    def test_an_inherited_guard_test_counts(self):
        self.assertEqual(self.run_check(dict(self.entry, guards=['test_sample.Sample.test_kept']))[0], [])

    def test_removed_fix_comment_fails(self):
        (self.root / 'code.lua').write_text('local a=1\n', encoding='utf-8')
        self.assertIn('has no FIX(sample-fix) comment', ' '.join(self.run_check(self.entry)[0]))

    def test_comment_without_its_dependency_fails(self):
        (self.root / 'code.lua').write_text('-- FIX(sample-fix) #1: what it does.\nlocal b=2\n', encoding='utf-8')
        self.assertIn('no "Depends on:" line', ' '.join(self.run_check(self.entry)[0]))

    def test_missing_guard_test_fails(self):
        errors = self.run_check(dict(self.entry, guards=['test_sample.Sample.test_gone']))[0]
        self.assertIn('does not exist', ' '.join(errors))

    def test_no_guard_needs_a_stated_gap(self):
        self.assertIn('no guard test', ' '.join(self.run_check(dict(self.entry, guards=[]))[0]))
        errors, notes = self.run_check(dict(self.entry, guards=[], gap='Needs a native fixture.'))
        self.assertEqual(errors, [])
        self.assertEqual(len(notes), 1)

    def test_unregistered_fix_comment_fails(self):
        with (self.root / 'code.lua').open('a', encoding='utf-8') as handle:
            handle.write('-- FIX(other-fix) #2\n-- Depends on: x\n')
        self.assertIn('FIX(other-fix) has no entry', ' '.join(self.run_check(self.entry)[0]))

    def test_unregistered_fix_comment_in_a_starter_pyw_fails(self):
        (self.root / 'starter.pyw').write_text('# FIX(pyw-fix) #3\n# Depends on: y\n', encoding='utf-8')
        (self.root / registry.REGISTRY).write_text(json.dumps({'fixes': [self.entry]}), encoding='utf-8')
        errors, _ = registry.check(self.root, files=['code.lua', 'test_sample.py', 'starter.pyw'])
        self.assertIn('FIX(pyw-fix) has no entry', ' '.join(errors))

    def test_lua_inside_a_python_file_is_read(self):
        (self.root / 'entry.py').write_text('LUA = r"""\n -- FIX(sample-fix) #1: in embedded Lua.\n'
                                            ' -- Depends on: the thing it needs.\n"""\n', encoding='utf-8')
        errors, _ = self.run_check(dict(self.entry, code=['code.lua', 'entry.py']))
        self.assertEqual(errors, [])

    def test_a_marked_fix_needs_two_guards_and_no_gap_excuses_it(self):
        (self.root / 'test_sample.py').write_text(
            'import unittest\nclass Sample(unittest.TestCase):\n    def test_guard(self):\n        pass\n'
            '    def test_second(self):\n        pass\n', encoding='utf-8')
        both = ['test_sample.Sample.test_guard', 'test_sample.Sample.test_second']
        for mark in ('must_stay_active', 'exploit'):
            with self.subTest(mark=mark):
                marked = dict(self.entry, **{mark: True}, guards=both[:1])
                self.assertIn('at least 2 guard tests', ' '.join(self.run_check(marked)[0]))
                self.assertIn('at least 2 guard tests', ' '.join(self.run_check(dict(marked, guards=[], gap='Later.'))[0]))
                self.assertEqual(self.run_check(dict(marked, guards=both)), ([], []))
                self.assertIn('true or false', ' '.join(self.run_check(dict(marked, **{mark: 'yes'}, guards=both))[0]))
                self.assertEqual(self.run_check(dict(self.entry, **{mark: False})), ([], []))

    def test_repeated_id_fails(self):
        self.assertIn('repeated', ' '.join(self.run_check(self.entry, self.entry)[0]))

    def test_depends_finds_fixes_by_dependency(self):
        self.run_check(self.entry)
        self.assertEqual([e['id'] for e in registry.depends('thing it needs', self.root)], ['sample-fix'])
        self.assertEqual(registry.depends('unrelated', self.root), [])


if __name__ == '__main__':
    unittest.main()
