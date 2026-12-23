"""tools/check_all.py runs the quick checks that apply to a repository (T3BackEndServer#1002)."""
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'tools'))
import check_all  # noqa: E402


def git(root, *args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false',
                           *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


class CheckAll(unittest.TestCase):
    def repository(self, code='import sys; print("why"); sys.exit(1)'):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / 'tools').mkdir()
        (root / 'tools' / 'check_lua_syntax.py').write_text(code, encoding='utf-8')
        git(root, 'init', '-q')
        git(root, 'add', '.')
        git(root, 'commit', '-qm', 'One')
        return root

    def run_in(self, root, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check_all.main(list(args), root)
        return code, out.getvalue() + err.getvalue()

    def test_every_script_it_names_is_a_check_with_a_condition(self):
        scripts = {script for script, _ in check_all.commands(HERE, 'base', 'text')}
        self.assertLessEqual({'check_shared_sections.py', 'check_fix_registry.py', 'check_commit_message.py',
                              'check_fix_removal.py', 'check_registry_coverage.py', 'check_public_wording.py'}, scripts)
        for script in scripts:
            self.assertTrue((HERE / 'tools' / script).is_file(), script)

    def test_a_failing_check_fails_the_run_and_shows_why(self):
        root = self.repository()
        git(root, 'update-ref', 'refs/remotes/origin/test', 'HEAD')
        code, out = self.run_in(root)
        self.assertEqual(code, 1)
        self.assertIn('FAILED check_lua_syntax.py', out)
        self.assertIn('why', out)

    def test_it_passes_only_when_it_could_find_the_commits_to_check(self):
        root = self.repository('')
        code, out = self.run_in(root)
        self.assertEqual(code, 1)
        self.assertIn('Run git fetch', out)
        git(root, 'update-ref', 'refs/remotes/origin/test', 'HEAD')
        self.assertEqual(self.run_in(root)[0], 0)

    def test_a_fork_is_compared_with_upstream(self):
        root = self.repository('')
        first = git(root, 'rev-parse', 'HEAD')
        git(root, 'update-ref', 'refs/remotes/origin/test', first)
        git(root, 'commit', '-qm', 'Two', '--allow-empty')
        git(root, 'update-ref', 'refs/remotes/upstream/test', 'HEAD')
        self.assertEqual(check_all.base_of(root), (git(root, 'rev-parse', 'HEAD'), 'upstream/test'))

    def test_the_pull_request_text_reaches_both_checks_that_read_it(self):
        chosen = dict((script, arguments) for script, arguments in check_all.commands(HERE, 'base', 'my text'))
        self.assertIn('--body-file=my text', chosen['check_registry_coverage.py'])
        self.assertEqual(chosen['check_public_wording.py'], ['--text', 'my text'])


if __name__ == '__main__':
    unittest.main()
