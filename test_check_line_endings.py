"""Text is stored with LF in this repository, and the check notices when it isn't (T3BackEndServer#1003)."""
from pathlib import Path
import contextlib
import io
import subprocess
import tempfile
import unittest

from tools import check_line_endings as endings

HERE = Path(__file__).resolve().parent


class LineEndings(unittest.TestCase):
    def repository(self, attributes, **files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.git(root, 'init', '-q')
        self.git(root, 'config', 'core.autocrlf', 'false')
        for name, data in files.items():
            (root / f'{name}.txt').write_bytes(data)
        self.git(root, 'add', '.')  # Stored before the attributes exist, as a file from an older commit is.
        (root / '.gitattributes').write_text(attributes, encoding='utf-8', newline='\n')
        self.git(root, 'add', '.gitattributes')
        return root

    def git(self, root, *args):
        subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)

    def test_this_repository_stores_text_with_lf(self):
        self.assertEqual(endings.problems(HERE), [])

    def test_crlf_and_mixed_text_is_named(self):
        root = self.repository('* text=auto\n', good=b'a\nb\n', crlf=b'a\r\nb\r\n', mixed=b'a\r\nb\n')
        self.assertEqual(endings.problems(root), ['crlf.txt', 'mixed.txt'])
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.assertEqual(endings.main(root), 1)
        self.assertIn('crlf.txt', error.getvalue())

    def test_a_file_without_a_rule_is_checked_too(self):
        self.assertEqual(endings.problems(self.repository('', crlf=b'a\r\n')), ['crlf.txt'])

    def test_exact_bytes_stay_free(self):
        self.assertEqual(endings.problems(self.repository('* -text\n', crlf=b'a\r\n')), [])

    def test_the_suggested_command_mends_it(self):
        root = self.repository('* text=auto\n', crlf=b'a\r\n')
        self.git(root, 'add', '--renormalize', '.')
        self.assertEqual(endings.problems(root), [])

    def test_our_own_text_has_a_rule(self):
        """Git's settings on one computer never decide how these are stored."""
        names = ['AGENTS.md', '.githooks/commit-msg', 'tools/check_line_endings.py', '.gitmessage']
        out = subprocess.run(['git', '-C', str(HERE), 'check-attr', 'text', '--', *names],
                             capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual([row for row in out if not row.endswith((': text: set', ': text: auto'))], [])
        self.assertEqual(len(out), len(names))


if __name__ == '__main__':
    unittest.main()
