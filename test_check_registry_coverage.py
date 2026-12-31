"""Guards for tools/check_registry_coverage.py (registry-coverage-ci, T3BackEndServer#869)."""
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'tools'))
import check_registry_coverage as coverage  # noqa: E402

ENTRY = {'id': 'sample-fix', 'issues': [1], 'summary': 'Sample.', 'code': ['host/fix.lua'],
         'depends_on': ['The thing it needs.'], 'guards': ['test_sample.Sample.test_guard'], 'in_game': 'pending'}
OLD = {'fixes': [dict(ENTRY, id='old-fix', code=['server.py'])]}
NEW = {'fixes': OLD['fixes'] + [ENTRY]}


class CoverageRuleTest(unittest.TestCase):
    def test_code_without_a_registry_entry_fails_and_lists_the_files(self):
        result = coverage.evaluate(['host/fix.lua', 'docs/notes.md'], OLD, OLD)
        self.assertFalse(result.ok)
        self.assertEqual(result.unguarded, ['host/fix.lua'])
        text = coverage.explain(result)
        self.assertIn('host/fix.lua', text)
        self.assertIn('Guards: none needed - <reason>', text)

    def test_code_with_an_entry_covering_it_passes(self):
        result = coverage.evaluate(['host/fix.lua', 'test_sample.py', 'regression_guards/fixes.json'], OLD, NEW)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.covered, ['host/fix.lua'])

    def test_an_entry_that_covers_none_of_the_changed_code_fails(self):
        result = coverage.evaluate(['lua/other.lua'], OLD, NEW)
        self.assertFalse(result.ok)
        self.assertEqual(result.stale, ['sample-fix'])
        self.assertEqual(result.unguarded, ['lua/other.lua'])

    def test_a_status_only_edit_does_not_register_a_change(self):
        status = {'fixes': [dict(OLD['fixes'][0], in_game='confirmed Dec 19', issues=[1, 2])]}
        self.assertFalse(coverage.evaluate(['server.py'], OLD, status).ok)
        changed = {'fixes': [dict(OLD['fixes'][0], guards=OLD['fixes'][0]['guards'] + ['test_x.X.test_y'])]}
        self.assertTrue(coverage.evaluate(['server.py'], OLD, changed).ok)

    def test_moved_guards_neither_claim_coverage_nor_make_another_fix_stale(self):
        moved = dict(OLD['fixes'][0], guards=['sub-dir/test_split.Sample.test_guard'], issues=[1, 2])
        result = coverage.evaluate(['host/fix.lua', 'sub-dir/test_split.py'], OLD, {'fixes': [moved, ENTRY]})
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.covered, ['host/fix.lua'])
        result = coverage.evaluate(['server.py'], OLD, {'fixes': [moved]})
        self.assertFalse(result.ok)
        self.assertEqual(result.unguarded, ['server.py'])
        self.assertEqual(result.covered, [])
        stale = dict(ENTRY, id='unrelated', code=['elsewhere.py'])
        result = coverage.evaluate(['host/fix.lua'], OLD, {'fixes': [moved, ENTRY, stale]})
        self.assertEqual(result.stale, ['unrelated'])

        kept = 'test_sample.Sample.test_second'
        before = dict(ENTRY, guards=[ENTRY['guards'][0], kept])
        split = dict(before, guards=['test_split.Sample.test_guard', kept])
        self.assertEqual(coverage.touched_entries({'fixes': [before]}, {'fixes': [split]}), [])

    def test_a_recorded_module_split_can_move_the_class_and_matching_history(self):
        first = ENTRY['guards'][0]
        second = 'test_sample.Sample.test_second'
        moved = 'test_split.Split.test_guard'
        before = dict(ENTRY, guards=[first, second], changed=[{'guards': [{'test': first, 'reason': 'same'}]}])
        after = dict(before, guards=[moved, second], changed=[{'guards': [{'test': moved, 'reason': 'same'}]}])
        record = {'fix': ENTRY['id'], 'dropped': [first], 'by': [moved]}
        old = {'fixes': [before]}
        new = {'fixes': [after], 'replaced': [record]}
        self.assertEqual(coverage.touched_entries(old, new), [])
        self.assertEqual(before['changed'][0]['guards'][0]['test'], first)
        self.assertEqual(coverage.touched_entries(old, {'fixes': [after]}), [after])
        self.assertEqual(coverage.touched_entries(dict(old, replaced=[record]), new), [after])
        self.assertEqual(coverage.touched_entries(old, dict(new, replaced=True)), [after])
        for wrong in (dict(record, fix='another'), dict(record, by=[second]), dict(record, dropped=[second])):
            self.assertEqual(coverage.touched_entries(old, dict(new, replaced=[wrong])), [after])
        for edit in ({'test': second, 'reason': 'same'}, {'test': moved, 'reason': 'edited'}):
            changed = dict(after, changed=[{'guards': [edit]}])
            self.assertEqual(coverage.touched_entries(old, dict(new, fixes=[changed])), [changed])

    def test_other_guard_or_entry_edits_still_count(self):
        first = ENTRY['guards'][0]
        second = 'test_sample.Sample.test_second'
        moved = 'test_split.Sample.test_guard'
        before = dict(ENTRY, guards=[first, second])
        old = {'fixes': [before]}
        for guards in ([moved], [moved, second, 'test_split.Sample.test_more'], [second, moved],
                       [moved, moved], ['test_split.Sample.test_other', second],
                       ['test_sample.Other.test_guard', second], ['bad.test_guard', second], [None, second]):
            with self.subTest(guards=guards):
                after = dict(before, guards=guards)
                self.assertEqual(coverage.touched_entries(old, {'fixes': [after]}), [after])
        other = 'test_other.Sample.test_guard'
        repeated = dict(ENTRY, guards=[first, other])
        ambiguous = dict(repeated, guards=[moved, other])
        self.assertEqual(coverage.touched_entries({'fixes': [repeated]}, {'fixes': [ambiguous]}), [ambiguous])
        swapped = dict(repeated, guards=[other, first])
        self.assertEqual(coverage.touched_entries({'fixes': [repeated]}, {'fixes': [swapped]}), [swapped])
        for edit in (dict(summary='Edited'), dict(code=['other.py']), dict(depends_on=['Edited']),
                     dict(must_stay_active=True), dict(changed=[{'issue': 1}])):
            after = dict(before, guards=[moved, second], **edit)
            self.assertEqual(coverage.touched_entries(old, {'fixes': [after]}), [after])

    def test_the_files_field_is_read_like_code(self):
        entry = {k: v for k, v in ENTRY.items() if k != 'code'}
        self.assertTrue(coverage.evaluate(['host/fix.lua'], {}, {'fixes': [dict(entry, files=['host/fix.lua'])]}).ok)

    def test_docs_tests_and_lists_only_pass(self):
        changed = ['docs/a.md', 'README.md', 'project/milestones/M1-x.md', '.github/workflows/checks.yml',
                   'test_sample.py', 'regression_guards/fixes.json', 'store-maps.json', 'shared-contracts.json',
                   'testdata/team_switch.json', 'tools/flag_capture_fixture.lua', '.claude/settings.json',
                   'servers/server-group.json']
        result = coverage.evaluate(changed, OLD, OLD)
        self.assertTrue(result.ok)
        self.assertEqual(result.reason, 'No code changed.')

    def test_code_and_runtime_json_count_as_code(self):
        for name in ('server.py', 'host/lua/Damnation/map.json', 'runtime-fixes/bot-approaches.json',
                     'tools/release_step.ps1', 'linux/run.sh', 'Start.bat', 'x.cmd', 'a.js', 'a.ts', 'n.cpp',
                     'n.h', 'n.cs', 'lua/client.lua', 'tools/community_map_editor/effect_catalogue.json'):
            self.assertTrue(coverage.is_code(name), name)

    def test_a_guards_line_with_a_reason_passes(self):
        body = 'Summary\n\nGuards: none needed - only renames a log message.\n'
        result = coverage.evaluate(['server.py'], OLD, OLD, body=body)
        self.assertTrue(result.ok)
        self.assertIn('only renames a log message.', result.reason)
        for missing in ('Guards: none needed -', 'Guards: none needed', 'We need no Guards: none needed - x'):
            self.assertFalse(coverage.evaluate(['server.py'], OLD, OLD, body=missing).ok, missing)
        self.assertTrue(coverage.evaluate(['server.py'], OLD, OLD, body='guards: None needed: data only').ok)

    def test_promotion_heads_and_the_release_label_are_exempt(self):
        for head in ('test', 'production'):
            self.assertTrue(coverage.evaluate(['server.py'], OLD, OLD, head_ref=head).ok, head)
        self.assertFalse(coverage.evaluate(['server.py'], OLD, OLD, head_ref='dev/someone').ok)
        self.assertTrue(coverage.evaluate(['server.py'], OLD, OLD, labels=['bug', 'no-guards-needed']).ok)

    def test_pull_request_details_come_from_the_api_and_a_fork_head_is_no_promotion(self):
        pr = {'body': 'Guards: none needed - data only', 'labels': [{'name': 'no-guards-needed'}],
              'head': {'ref': 'test', 'repo': {'full_name': 'Tribes3-Modded/Repo'}}}
        self.assertEqual(coverage.pull_request_details(pr, 'tribes3-modded/repo'),
                         ('Guards: none needed - data only', 'test', ['no-guards-needed']))
        fork = dict(pr, body=None, labels=[], head={'ref': 'test', 'repo': {'full_name': 'someone/Repo'}})
        self.assertEqual(coverage.pull_request_details(fork, 'Tribes3-Modded/Repo'), ('', '', []))
        deleted = dict(pr, head={'ref': 'production', 'repo': None})
        self.assertEqual(coverage.pull_request_details(deleted, 'Tribes3-Modded/Repo')[1], '')

    def test_the_workflow_reads_the_description_through_the_api_not_the_event(self):
        text = (Path(__file__).resolve().parent / '.github/workflows/checks.yml').read_text(encoding='utf-8')
        self.assertNotIn('github.event.pull_request.body', text)
        step = text.split('- name: Check code changes carry regression guards', 1)[1].split('\n      - ', 1)[0]
        self.assertIn("if: github.event_name == 'pull_request' && github.base_ref == 'test'", step)
        self.assertIn('REGISTRY_READ_TOKEN: ${{ github.token }}', step)
        self.assertIn('--pr "', step)
        # A private repository's pulls API needs read access to pull requests (HTTP 403 without it).
        before = text.split('- name: Check code changes carry regression guards', 1)[0]
        job = before[[m.start() for m in re.finditer(r'\n  [a-z-]+:\n', before)][-1]:]
        self.assertIn('    permissions:\n      contents: read\n      pull-requests: read\n', job)


class GitDiffTest(unittest.TestCase):
    """End to end against a scratch repository, the way CI calls it."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.git('init', '-q', '-b', 'test')
        self.write('server.py', 'x = 1\n')
        self.write(coverage.REGISTRY, json.dumps(OLD))
        self.base = self.commit('base')

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
                   GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')
        return subprocess.run(['git', '-c', 'commit.gpgsign=false', *args],
                              cwd=self.root, env=env, capture_output=True, text=True, check=True).stdout.strip()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def run_check(self, head):
        return coverage.evaluate(coverage.changed_files(self.root, self.base, head),
                                 coverage.registry_at(self.root, self.base), coverage.registry_at(self.root, head))

    def test_code_only_fails_and_code_with_its_entry_passes(self):
        self.write('host/fix.lua', 'return 1\n')
        code_only = self.commit('code')
        self.assertFalse(self.run_check(code_only).ok)
        self.write(coverage.REGISTRY, json.dumps(NEW))
        self.assertTrue(self.run_check(self.commit('register')).ok)

    def test_docs_only_and_deleted_code_pass(self):
        self.write('docs/a.md', 'text\n')
        (self.root / 'server.py').unlink()
        self.assertTrue(self.run_check(self.commit('docs')).ok)

    def test_a_missing_base_registry_reads_as_empty(self):
        (self.root / coverage.REGISTRY).unlink()
        self.write('host/fix.lua', 'return 1\n')
        head = self.commit('no registry')
        self.assertEqual(coverage.registry_at(self.root, head), {})
        self.assertFalse(self.run_check(head).ok)


if __name__ == '__main__':
    unittest.main()
