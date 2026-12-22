"""Guards for tools/check_lua_syntax.py (lua-syntax-check, T3BackEndServer#1002)."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
import check_lua_syntax as check  # noqa: E402


class LuaSyntax(unittest.TestCase):
    def test_every_tracked_file_compiles(self):
        problem = check.compiler()
        names = check.tracked(ROOT)
        self.assertTrue(names)
        self.assertEqual([e for n in names if (e := problem((ROOT / n).read_bytes(), n))], [])

    def test_an_error_is_found_with_its_file_and_line(self):
        problem = check.compiler()
        self.assertTrue(problem(b'local a = 1\nif a then\n', 'x.lua').startswith('x.lua:3:'))
        self.assertIn('too many local variables', problem(b'local a\n' * 201, 'x.lua'))
        self.assertIsNone(problem(b'local a <const> = 7 // 2\ngoto done\n::done::\n', 'x.lua'))  # Lua 5.4

    def test_nothing_runs_and_build_marks_and_other_bytes_pass(self):
        problem = check.compiler()
        self.assertIsNone(problem(b"error('this ran')\n", 'x.lua'))
        self.assertIsNone(problem(b"\xef\xbb\xbflocal a = assert((@@SOME_PATH@@):match('x'))\nlocal b = '\xff'\n", 'x.lua'))

    def test_a_pasted_file_counts_as_nothing(self):
        problem = check.compiler()
        self.assertIsNone(problem(b'local f = (function()\r\n@@SOME_FILE@@\r\nend)()\r\n', 'x.lua'))
        self.assertIn('x.lua:4:', problem(b'local f = (function()\n@@SOME_FILE@@\nend)()\nx = = 1\n', 'x.lua'))

    def test_a_broken_or_missing_file_list_fails_the_command(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch('sys.stdout'), mock.patch('sys.stderr'):
            root = Path(folder)
            (root / 'good.lua').write_text('return 1\n', encoding='utf-8')
            (root / 'bad.lua').write_text('return return\n', encoding='utf-8')
            self.assertEqual(check.main(['good.lua'], root), 0)
            self.assertEqual(check.main(['good.lua', 'bad.lua'], root), 1)
            with mock.patch.object(check, 'tracked', return_value=[]):
                self.assertEqual(check.main([], root), 1)

    def test_ci_runs_it(self):
        workflow = (ROOT / '.github' / 'workflows' / 'checks.yml').read_text(encoding='utf-8')
        self.assertIn('- run: python tools/check_lua_syntax.py\n', workflow)
        self.assertLess(workflow.index('pip install -r requirements-dev.txt'), workflow.index('tools/check_lua_syntax.py'))


if __name__ == '__main__':
    unittest.main()
