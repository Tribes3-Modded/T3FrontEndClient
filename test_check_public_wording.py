import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import check_public_wording as check

ROOT = Path(__file__).resolve().parent
DIFF = '''diff --git a/lua/a.lua b/lua/a.lua
--- a/lua/a.lua
+++ b/lua/a.lua
@@ -4,0 +5,2 @@ x
+plain
+-- stops a cheat
@@ -9 +11 @@
--- old exploit note
+new note
'''


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = check.main([str(arg) for arg in args])
    return code, out.getvalue()


class PublicWording(unittest.TestCase):
    def test_it_says_where_a_word_is_and_never_repeats_it(self):
        texts = [('the title', 'Fix an Exploit'), ('the description', None), ('the branch name', 'dev/someone')]
        self.assertEqual(check.findings(texts, DIFF), ['the title', 'lua/a.lua:6'])
        out = io.StringIO()
        with mock.patch.object(check, 'is_public', return_value=(True, 'GitHub')), contextlib.redirect_stderr(out), \
                contextlib.redirect_stdout(out):
            self.assertEqual(check.report(check.findings(texts, DIFF)), 1)
        self.assertNotRegex(out.getvalue().lower(), 'exploit|cheat')

    def test_removed_lines_and_the_rule_files_are_free(self):
        self.assertEqual(check.findings([], DIFF.replace('+-- stops a cheat', '+-- fine')), [])
        self.assertEqual(check.findings([], DIFF.replace('lua/a.lua', 'AGENTS.md')), [])

    def test_a_new_file_name_counts_even_without_text_lines(self):
        diff = 'diff --git a/x/cheat.png b/x/cheat.png\nnew file mode 100644\nBinary files /dev/null and b/x/cheat.png differ\n'
        self.assertEqual(check.findings([], diff), ['the name of a new file'])

    def test_only_a_private_repository_is_free_and_unknown_counts_as_public(self):
        self.assertFalse(check.is_public({'repository': {'private': True}})[0])
        self.assertTrue(check.is_public({'repository': {'private': False}})[0])
        self.assertTrue(check.is_public({'repository': {}})[0])
        for result, public in ((mock.Mock(returncode=0, stdout=b'true'), False), (mock.Mock(returncode=0, stdout=b'false'), True),
                               (mock.Mock(returncode=1, stdout=b''), True), (OSError(), True)):
            with mock.patch.object(check.subprocess, 'run', side_effect=[result]):
                self.assertIs(check.is_public(repo='o/r')[0], public)

    def test_github_is_asked_only_when_a_word_was_found(self):
        with mock.patch.object(check, 'is_public') as asked, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check.report([]), 0)
        asked.assert_not_called()

    def test_the_commands_read_the_message_the_event_and_a_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'f'
            with mock.patch.object(check, 'git', return_value=''), mock.patch.object(check, 'is_public', return_value=(True, 'GitHub')):
                path.write_text('Fix the door\n\n# an exploit in a comment line\n', encoding='utf-8')
                self.assertEqual(run('--commit', path)[0], 0)
                path.write_text('Fix the loophole\n', encoding='utf-8')
                self.assertEqual(run('--commit', path)[0], 1)
                code, text = run('--text', path)
                self.assertEqual(code, 1)
                self.assertIn('line 1', text)
                for title, want in (('Fix the door', 0), ('Fix abuse of the door', 1)):
                    path.write_text(json.dumps({'repository': {'private': False}, 'pull_request':
                                                {'title': title, 'body': None, 'head': {'ref': 'dev/someone'},
                                                 'base': {'ref': 'test'}}}), encoding='utf-8')
                    self.assertEqual(run('--pr-event', path, '--base', 'a', '--head', 'b')[0], want)

    def test_a_text_is_checked_in_a_private_repository_too(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(check, 'git', return_value=''), \
                mock.patch.object(check, 'is_public', return_value=(False, 'GitHub')):
            path = Path(folder) / 'f'
            path.write_text('Fix the loophole\n', encoding='utf-8')
            self.assertEqual(run('--text', path)[0], 1)
            self.assertEqual(run('--commit', path)[0], 0)

    def check_pull(self, head, base, title='Promote', body=None, message='Stop a cheat', diff='', fork=False):
        def git(*args):
            return 'c1\n' if args[0] == 'rev-list' else message if args[0] == 'log' else diff
        event = {'repository': {'private': False}, 'pull_request': {
            'title': title, 'body': body, 'base': {'ref': base, 'repo': {'full_name': 'o/r'}},
            'head': {'ref': head, 'repo': {'full_name': 'fork/r' if fork else 'o/r'}}}}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(check, 'git', side_effect=git):
            path = Path(folder) / 'event'
            path.write_text(json.dumps(event), encoding='utf-8')
            return run('--pr-event', path, '--base', 'a', '--head', 'b')[0]

    def test_a_promotion_is_not_stopped_by_text_that_is_already_public(self):
        for head, base in (('test', 'production'), ('production', 'main')):
            with self.subTest(base=base):
                self.assertEqual(self.check_pull(head, base), 0)
                self.assertEqual(self.check_pull(head, base, message='Fine', diff=DIFF), 0)

    def test_a_promotion_still_has_its_title_and_description_checked(self):
        for head, base in (('test', 'production'), ('production', 'main')):
            with self.subTest(base=base):
                self.assertEqual(self.check_pull(head, base, title='Stop a cheat'), 1)
                self.assertEqual(self.check_pull(head, base, body='Stops a cheat'), 1)

    def test_every_other_pull_request_has_its_commits_and_lines_checked(self):
        for head, base, fork in (('dev/someone', 'test', False), ('test', 'test', True), ('dev/someone', 'production', False),
                                 ('test', 'production', True), ('test', 'main', False)):
            with self.subTest(head=head, base=base, fork=fork):
                self.assertEqual(self.check_pull(head, base, fork=fork), 1)
                self.assertEqual(self.check_pull(head, base, message='Fine', diff=DIFF, fork=fork), 1)
                self.assertEqual(self.check_pull(head, base, message='Fine', fork=fork), 0)

    def test_the_hook_and_ci_run_it(self):
        self.assertIn('check_public_wording.py" --commit "$1"', (ROOT / '.githooks/commit-msg').read_text(encoding='utf-8'))
        self.assertIn('check_public_wording.py --pr-event "$GITHUB_EVENT_PATH"',
                      (ROOT / '.github/workflows/checks.yml').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
