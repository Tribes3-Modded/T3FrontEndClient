"""Guards for tools/check_fix_removal.py (fix-removal-ci, T3BackEndServer#1002)."""
from contextlib import redirect_stderr, redirect_stdout
import copy
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'tools'))
import check_fix_removal as removal  # noqa: E402

GUARDS = ['test_s.S.test_a', 'test_s.S.test_b']


def fix(name, **more):
    return {'id': name, 'issues': [1], 'summary': 'S.', 'code': ['a.lua', 'b.lua'], 'depends_on': ['X.'],
            'guards': list(GUARDS), 'in_game': 'pending', **more}


BASE = {'fixes': [fix('plain'), fix('hole', must_stay_active=True)]}
RECORD = {'fix': 'plain', 'by': ['better'], 'issue': 'T3BackEndServer#1', 'reason': 'The new fix covers both cases.'}


def problems(head, base=BASE, **more):
    return removal.evaluate(base, head, **more)[0]


def changed(name, **fields):
    head = copy.deepcopy(BASE)
    next(e for e in head['fixes'] if e['id'] == name).update(fields)
    return head


class RemovalRules(unittest.TestCase):
    def test_a_deleted_entry_fails(self):
        for name in ('plain', 'hole'):
            head = {'fixes': [e for e in BASE['fixes'] if e['id'] != name]}
            self.assertEqual(len(problems(head)), 1)
            self.assertIn(f'"{name}" is gone', problems(head)[0])

    def test_the_mark_never_goes_away(self):
        for value in (False, None, 'true'):
            self.assertIn('no longer marked', problems(changed('hole', must_stay_active=value))[0])

    def test_the_older_spelling_counts_the_same(self):
        old = {'fixes': [fix('hole', exploit=True)]}
        new = {'fixes': [fix('hole', must_stay_active=True)]}
        self.assertEqual(removal.evaluate(old, new)[0], [])
        self.assertEqual(removal.evaluate(new, old)[0], [])
        for before in (old, new):
            self.assertIn('no longer marked', removal.evaluate(before, {'fixes': [fix('hole')]})[0][0])
            fewer = dict(fix('hole', must_stay_active=True), guards=fix('hole')['guards'][:1])
            self.assertTrue(removal.evaluate(before, {'fixes': [fewer]})[0])

    def test_a_marked_fix_keeps_every_guard_and_file(self):
        self.assertTrue(problems(changed('hole', guards=[GUARDS[0], 'test_s.S.test_new'])))
        self.assertTrue(problems(changed('hole', code=['a.lua'])))

    def test_fewer_guards_fails_but_a_renamed_guard_passes_with_a_note(self):
        self.assertIn('fewer guard tests', problems(changed('plain', guards=[GUARDS[0]]))[0])
        self.assertTrue(problems(changed('plain', guards=[GUARDS[0], GUARDS[0]])))
        found, notes, _ = removal.evaluate(BASE, changed('plain', guards=[GUARDS[0], 'test_s.S.test_new']))
        self.assertEqual(found, [])
        self.assertIn(GUARDS[1], notes[0])

    def test_normal_changes_pass(self):
        head = changed('hole', guards=GUARDS + ['test_s.S.test_c'], in_game='confirmed', summary='Clearer.')
        head['fixes'].append(fix('new'))
        self.assertEqual(removal.evaluate(BASE, BASE), ([], [], []))
        self.assertEqual(removal.evaluate(BASE, head), ([], [], []))
        self.assertEqual(removal.evaluate({}, head), ([], [], []))

    def test_a_kit_copy_of_a_backend_fix_counts(self):
        base, gone = {'files': {'host/a.lua': ['x', 'y']}}, {'files': {'host/a.lua': ['y']}}
        moved = {'files': {'host/a.lua': ['y'], 'host/b.lua': ['x']}}
        self.assertIn('"x"', problems(BASE, mirror_base=base, mirror_head=gone)[0])
        self.assertEqual(problems(BASE, mirror_base=base, mirror_head=moved), [])


class ReplacementRecords(unittest.TestCase):
    def head(self, name='plain', taker=None, **record):
        fixes = [e for e in BASE['fixes'] if e['id'] != name] + [taker or fix('better')]
        return {'fixes': fixes, 'replaced': [{**RECORD, 'fix': name, **record}]}

    def test_a_complete_record_passes_and_is_new(self):
        found, _, new = removal.evaluate(BASE, self.head())
        self.assertEqual(found, [])
        self.assertEqual(len(new), 1)

    def test_an_incomplete_record_fails(self):
        for bad in ({'by': []}, {'by': ['nobody']}, {'by': 'better'}, {'reason': 'moved'}, {'issue': ''}):
            self.assertTrue(problems(self.head(**bad)), bad)

    def test_a_marked_fix_is_only_replaced_by_a_marked_fix(self):
        self.assertTrue(problems(self.head('hole')))
        self.assertEqual(problems(self.head('hole', taker=fix('better', must_stay_active=True))), [])

    def test_a_record_can_replace_one_guard_but_not_with_an_old_one(self):
        head = changed('hole', guards=[GUARDS[0], 'test_s.S.test_new'])
        head['replaced'] = [{**RECORD, 'fix': 'hole', 'dropped': [GUARDS[1]], 'by': ['test_s.S.test_new']}]
        self.assertEqual(problems(head), [])
        head = changed('hole', guards=[GUARDS[0]])
        head['replaced'] = [{**RECORD, 'fix': 'hole', 'dropped': [GUARDS[1]], 'by': [GUARDS[0]]}]
        self.assertTrue(problems(head))

    def test_an_earlier_record_stays(self):
        old = self.head()
        self.assertEqual(removal.evaluate(old, old), ([], [], []))
        self.assertTrue(problems({'fixes': old['fixes']}, base=old))


class Approval(unittest.TestCase):
    ROLES = {'boss': 'admin', 'kit-boss': 'maintain', 'dev': 'write', 'author': 'admin'}

    def by(self, *reviews):
        made = [{'user': {'login': login}, 'state': state, 'commit_id': commit} for login, state, commit in reviews]
        return removal.approved('Author', 'new', made, self.ROLES.get)

    def test_only_another_admin_on_the_newest_commit_counts(self):
        self.assertEqual(self.by(('Boss', 'APPROVED', 'new')), 'boss')
        self.assertEqual(self.by(('kit-boss', 'APPROVED', 'new')), 'kit-boss')
        self.assertIsNone(self.by())
        self.assertIsNone(self.by(('author', 'APPROVED', 'new')))
        self.assertIsNone(self.by(('dev', 'APPROVED', 'new')))
        self.assertIsNone(self.by(('boss', 'APPROVED', 'old')))
        self.assertIsNone(self.by(('boss', 'COMMENTED', 'new')))

    def test_a_later_refusal_counts_but_a_later_comment_does_not(self):
        self.assertIsNone(self.by(('boss', 'APPROVED', 'new'), ('boss', 'CHANGES_REQUESTED', 'new')))
        self.assertEqual(self.by(('boss', 'APPROVED', 'new'), ('boss', 'COMMENTED', 'new')), 'boss')

    def test_only_a_promotion_inside_the_repository_skips_the_review(self):
        def pr(head, base, repo='o/r'):
            return {'head': {'ref': head, 'repo': {'full_name': repo}}, 'base': {'ref': base}}
        self.assertTrue(removal.is_promotion(pr('test', 'production'), 'o/r'))
        self.assertFalse(removal.is_promotion(pr('dev/x', 'test'), 'o/r'))
        self.assertFalse(removal.is_promotion(pr('test', 'production', 'fork/r'), 'o/r'))


class EmptiedGuards(unittest.TestCase):
    FULL = """import unittest
from helpers import check_it
class Base(unittest.TestCase):
    def test_inherited(self):
        self.assertEqual(run(), 1)
    def scene(self, lua):
        self.lua.execute(lua)
class S(Base):
    def test_plain(self):
        self.assertTrue(run())
    def test_helper(self):
        check_it(1)
    def test_lua(self):
        self.scene('assert(shots == 1)')
    def test_quiet(self):
        validate()
"""
    HELPERS = 'def check_it(value):\n    assert value\n'
    NAMES = ['test_inherited', 'test_plain', 'test_helper', 'test_lua', 'test_quiet']

    def emptied(self, after, helpers=HELPERS):
        registry = {'fixes': [{'id': 'x', 'guards': [f'test_s.S.{name}' for name in self.NAMES]}]}
        return removal.emptied(registry, registry, {'test_s.py': self.FULL, 'helpers.py': self.HELPERS}.get,
                               {'test_s.py': after, 'helpers.py': helpers}.get)

    def test_unchanged_and_renamed_helpers_pass(self):
        self.assertEqual(self.emptied(self.FULL), [])
        self.assertEqual(self.emptied(self.FULL.replace('check_it', 'look'), 'def look(v):\n    assert v\n'), [])

    def test_a_guard_that_no_longer_checks_fails(self):
        for old, new in (('self.assertTrue(run())', 'pass'), ('self.assertTrue(run())', 'self.assertTrue(True)'),
                         ('self.assertTrue(run())', 'return\n        self.assertTrue(run())'),
                         ('self.assertTrue(run())', "self.skipTest('later')\n        self.assertTrue(run())"),
                         ('self.assertEqual(run(), 1)', 'run()'), ("'assert(shots == 1)'", "'shots = 1'"),
                         ('    def test_plain', "    @unittest.skip('later')\n    def test_plain")):
            with self.subTest(new=new):
                self.assertEqual(len(self.emptied(self.FULL.replace(old, new))), 1)
        self.assertEqual(len(self.emptied(self.FULL, 'def check_it(value):\n    print(value)\n')), 1)
        skipped = self.FULL.replace('class S(', "@unittest.skip('later')\nclass S(")
        self.assertGreaterEqual(len(self.emptied(skipped)), 3)


class WholeCheck(unittest.TestCase):
    """The case this check was written for, in a real Git repository."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.git('init', '-q', '-b', 'test')
        self.commit(BASE, {'a.lua': '-- FIX' '(hole)\n-- Depends on: X.\n', 'test_s.py': 'guards\n'})
        self.git('checkout', '-q', '-b', 'work')

    def git(self, *args):
        subprocess.run(['git', '-C', str(self.root), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                        '-c', 'commit.gpgsign=false', *args], check=True, capture_output=True)

    def commit(self, registry, files):
        (self.root / 'regression_guards').mkdir(exist_ok=True)
        for name, text in {removal.REGISTRY: json.dumps(registry) if registry else None, **files}.items():
            path = self.root / name
            path.write_text(text, encoding='utf-8') if text is not None else path.unlink()
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'x')

    def run_check(self, *more, **patches):
        with mock.patch.object(removal, 'ROOT', self.root), mock.patch.dict(os.environ, {'GITHUB_ACTIONS': ''}), \
                mock.patch('sys.stdout'), mock.patch('sys.stderr'):
            return removal.main(['--base', 'test', *more])

    def test_comment_entry_and_guards_removed_together_fails(self):
        self.commit({'fixes': [BASE['fixes'][0]]}, {'a.lua': '\n', 'test_s.py': None})
        self.assertEqual(self.run_check(), 1)

    def test_a_removed_registry_fails(self):
        self.commit(None, {})
        self.assertEqual(self.run_check(), 1)

    def test_an_ordinary_change_passes_even_when_test_moved_on(self):
        self.commit(BASE, {'c.lua': 'x\n'})
        self.git('checkout', '-q', 'test')
        self.commit({'fixes': BASE['fixes'] + [fix('landed-meanwhile')]}, {})
        self.git('checkout', '-q', 'work')
        self.assertEqual(self.run_check(), 0)

    def test_an_emptied_guard_fails(self):
        guard = 'import unittest\nclass C(unittest.TestCase):\n    def test_one(self):\n        self.assertTrue(%s)\n'
        registry = {'fixes': [fix('plain', guards=['test_real.C.test_one'])]}
        self.git('checkout', '-q', 'test')
        self.commit(registry, {'test_real.py': guard % 'run()'})
        self.git('checkout', '-q', '-B', 'work')
        self.commit(registry, {'test_real.py': guard % 'other()'})
        self.assertEqual(self.run_check(), 0)
        self.commit(registry, {'test_real.py': guard % 'True'})
        self.assertEqual(self.run_check(), 1)

    def test_dropping_a_fix_while_merging_test_fails(self):
        self.git('checkout', '-q', 'test')
        self.commit({'fixes': BASE['fixes'] + [fix('landed-meanwhile')]}, {})
        self.git('checkout', '-q', 'work')
        self.commit(BASE, {'c.lua': 'x\n'})
        self.git('merge', '-q', '-s', 'ours', '-m', 'merge', 'test')
        self.assertEqual(self.run_check(), 1)

    def check_pull_request(self, head, base, *reviews, repo='o/r'):
        """(exit code, what it printed) for a pull request between these branches, with these reviews."""
        sha = subprocess.run(['git', '-C', str(self.root), 'rev-parse', 'HEAD'], check=True, capture_output=True,
                             text=True).stdout.strip()
        roles = {'author': 'admin', 'boss': 'admin', 'dev': 'write'}

        def api(path):
            if path.endswith('/permission'):
                return {'role_name': roles[path.split('/')[-2]]}
            if '/reviews' in path:
                return [{'user': {'login': name}, 'state': 'APPROVED', 'commit_id': sha} for name in reviews]
            return {'user': {'login': 'author'}, 'base': {'ref': base},
                    'head': {'ref': head, 'repo': {'full_name': repo}}}
        out = io.StringIO()
        with mock.patch.object(removal, 'ROOT', self.root), mock.patch.object(removal, 'api', api), \
                redirect_stdout(out), redirect_stderr(out):
            return removal.main(['--base', 'test', '--pr', '1', '--repo', 'o/r']), out.getvalue()

    def test_into_test_a_complete_record_is_enough(self):
        self.commit({'fixes': [BASE['fixes'][1], fix('better')], 'replaced': [RECORD]}, {})
        self.assertEqual(self.check_pull_request('dev/x', 'test')[0], 0)
        self.assertEqual(self.check_pull_request('dev/x', 'test', repo='fork/r')[0], 0)

    def test_into_test_the_record_itself_stays_as_strict(self):
        marked = {'fixes': [BASE['fixes'][0], fix('better')], 'replaced': [{**RECORD, 'fix': 'hole'}]}
        unexplained = {'fixes': [BASE['fixes'][1], fix('better')], 'replaced': [{**RECORD, 'reason': 'moved'}]}
        for registry in ({'fixes': [BASE['fixes'][1]]}, marked, unexplained):
            self.commit(registry, {})
            self.assertEqual(self.check_pull_request('dev/x', 'test', 'boss')[0], 1)

    def test_straight_at_production_a_record_needs_another_admin(self):
        self.commit({'fixes': [BASE['fixes'][1], fix('better')], 'replaced': [RECORD]}, {})
        for base in ('production', 'main'):
            for reviews in ((), ('author',), ('dev',)):
                self.assertEqual(self.check_pull_request('dev/x', base, *reviews)[0], 1, (base, reviews))
            self.assertEqual(self.check_pull_request('dev/x', base, 'boss')[0], 0)
        self.assertEqual(self.check_pull_request('test', 'production', repo='fork/r')[0], 1)

    def test_a_promotion_lists_what_was_replaced(self):
        self.commit({'fixes': [BASE['fixes'][1], fix('better')], 'replaced': [RECORD]}, {})
        code, printed = self.check_pull_request('test', 'production')
        self.assertEqual(code, 0)
        self.assertIn('"plain" by better, T3BackEndServer#1', printed)
        self.assertIn(RECORD['reason'], printed)

    def test_a_replacement_needs_the_review(self):
        self.commit({'fixes': [BASE['fixes'][1], fix('better')], 'replaced': [RECORD]}, {})
        for answer, expected in (('Not approved.', 1), (None, 0)):
            with mock.patch.object(removal, 'review_problem', return_value=answer):
                self.assertEqual(self.run_check('--pr', '1', '--repo', 'o/r'), expected)


class Workflow(unittest.TestCase):
    def test_ci_runs_it_on_every_pull_request_with_full_history(self):
        text = (HERE / '.github' / 'workflows' / 'checks.yml').read_text(encoding='utf-8').replace('\r\n', '\n')
        jobs = re.split(r'^  (?=[\w-]+:\n)', text.split('\njobs:\n', 1)[1], flags=re.M)
        job = [j for j in jobs if 'tools/check_fix_removal.py' in j]
        self.assertEqual(len(job), 1)
        step = next(s for s in re.split(r'^      - ', job[0], flags=re.M) if 'tools/check_fix_removal.py' in s)
        self.assertIn("if: github.event_name == 'pull_request'\n", step)
        self.assertIn('--pr ', step)
        self.assertNotIn('continue-on-error', step)
        self.assertIn('fetch-depth: 0', job[0])
        self.assertIn('pull-requests: read', job[0])


class ApprovalLookup(unittest.TestCase):
    """CI tries the lookup on every pull request, so it can't fail for the first time when a record needs it."""

    def note(self, role):
        def api(path):
            if path.endswith('/permission'):
                if role is None:
                    raise removal.CheckError('Cannot read it (HTTP 403).')
                return {'role_name': role}
            return [] if '/reviews' in path else {'user': {'login': 'someone'}}
        with mock.patch.object(removal, 'api', api):
            return removal.lookup_note('o/r', 1)

    def test_a_working_lookup_is_named(self):
        self.assertIn('lookup works', self.note('admin'))

    def test_a_refused_or_empty_role_is_reported_and_never_raises(self):
        self.assertIn('does NOT work', self.note(None))
        self.assertIn('does NOT work', self.note(''))


if __name__ == '__main__':
    unittest.main()
