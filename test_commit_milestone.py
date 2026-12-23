"""Guards for the Milestone line in tools/check_commit_message.py (milestone-line-everywhere, T3BackEndServer#1002)."""
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'tools'))
import check_commit_message as check  # noqa: E402

WITHOUT, WITH = 'Draw flares with their cone\n', 'Draw flares with their cone\n\nMilestone: {}\n'


class MilestoneLine(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git('init', '-q')
        self.enterContext(mock.patch.object(check, 'ROOT', self.root))
        real = subprocess.run
        self.enterContext(mock.patch.object(check.subprocess, 'run',
                                            lambda *a, **k: real(*a, **{'cwd': self.root, **k})))

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c',
                               'commit.gpgsign=false', *args], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, message, *files):
        for name in files:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text('x', encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def run_check(self, *args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return check.main(list(args))

    def test_the_hook_asks_for_it_without_milestone_files(self):
        message = self.root / 'message'
        for text, code in ((WITHOUT, 1), (WITH.format('none'), 0), (WITH.format('M7'), 0), (WITH.format('soon'), 1)):
            message.write_text(text, encoding='utf-8')
            self.assertEqual(self.run_check(str(message)), code, text)

    def test_a_refused_message_is_named_where_git_kept_it(self):
        kept = self.root / 'main' / '.git' / 'worktrees' / 'next' / 'COMMIT_EDITMSG'  # a second worktree's path
        kept.parent.mkdir(parents=True)
        kept.write_text(WITHOUT, encoding='utf-8')
        shown = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(shown):
            self.assertEqual(check.main([str(kept)]), 1)
        self.assertIn(f'git commit -e -F "{kept.as_posix()}"', shown.getvalue())

    def test_ci_asks_for_it_without_milestone_files(self):
        base = self.commit('Start\n', check.SINCE)
        self.commit(WITH.format('none'))
        self.assertEqual(self.run_check('--range', f'{base}..HEAD'), 0)
        self.commit(WITHOUT)
        self.assertEqual(self.run_check('--range', f'{base}..HEAD'), 1)

    def test_commits_from_before_the_rule_pass(self):
        base = self.commit('Start\n', 'a')
        self.commit(WITHOUT)
        self.commit(WITH.format('none'), check.SINCE)
        self.assertEqual(self.run_check('--range', f'{base}..HEAD'), 0)

    def test_with_milestone_files_the_name_must_exist_in_that_commit(self):
        base = self.commit('Start\n', 'a')
        self.commit(WITHOUT)
        self.commit(WITH.format('M0'), 'project/milestones/M0-one.md')
        self.commit(WITH.format('M2'), 'project/milestones/M2-two.md')
        self.assertEqual(self.run_check('--range', f'{base}..HEAD'), 0)
        self.commit(WITH.format('M7'))
        self.assertEqual(self.run_check('--range', f'{base}..HEAD'), 1)


if __name__ == '__main__':
    unittest.main()
