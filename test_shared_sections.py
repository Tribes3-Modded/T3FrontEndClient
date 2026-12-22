"""Guards for tools/check_shared_sections.py (shared-rules-drift, T3BackEndServer#1002)."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'tools'))
import check_shared_sections as shared  # noqa: E402

RULE = '<!-- shared: start rule -->\n## Rule\n\nDo it.\n<!-- shared: end -->\n'


class SharedSections(unittest.TestCase):
    def checkout(self, text):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / 'AGENTS.md').write_text(text, encoding='utf-8')
        with mock.patch('sys.stdout'):
            shared.main(['--write'], root)
        return root

    def test_this_repository_matches_its_record(self):
        self.assertEqual(shared.problems(HERE), [])

    def test_a_change_in_one_copy_fails(self):
        root = self.checkout('Intro.\n' + RULE)
        self.assertEqual(shared.problems(root), [])
        (root / 'AGENTS.md').write_text('Intro.\n' + RULE.replace('Do it', 'Skip it'), encoding='utf-8')
        self.assertEqual(shared.problems(root), ['here: "rule" differs.'])

    def test_a_removed_section_fails_but_text_outside_is_free(self):
        root = self.checkout('Intro.\n' + RULE)
        (root / 'AGENTS.md').write_text('Another intro.\n' + RULE, encoding='utf-8')
        self.assertEqual(shared.problems(root), [])
        (root / 'AGENTS.md').write_text('Intro.\n', encoding='utf-8')
        self.assertEqual(shared.problems(root), ['here: "rule" is missing.'])

    def test_a_repository_that_changed_alone_differs_from_its_peers(self):
        one, two = self.checkout(RULE), self.checkout(RULE.replace('Do it', 'Skip it'))
        self.assertEqual(shared.problems(one), [])
        self.assertEqual(shared.problems(two), [])
        self.assertEqual(len(shared.problems(one, [two])), 1)

    def test_the_contributing_page_is_shared_as_a_whole(self):
        root = self.checkout(RULE)
        (root / shared.PAGE).write_text('One.\n', encoding='utf-8')
        with mock.patch('sys.stdout'):
            shared.main(['--write'], root)
        self.assertEqual(shared.problems(root), [])
        (root / shared.PAGE).write_text('Two.\n', encoding='utf-8')
        self.assertEqual(shared.problems(root), ['here: "CONTRIBUTING.md" differs.'])
        (root / shared.PAGE).unlink()
        self.assertEqual(shared.problems(root), ['here: "CONTRIBUTING.md" is missing.'])
        self.assertTrue((HERE / shared.PAGE).is_file())

    def test_broken_markers_are_refused(self):
        for text in (RULE.replace('<!-- shared: end -->', ''), RULE + RULE, RULE + '<!-- shared: end -->\n',
                     RULE.replace('start rule', 'start Rule')):
            with self.assertRaises(ValueError):
                shared.sections(text)

    def test_line_endings_do_not_matter(self):
        self.assertEqual(shared.sections(RULE), shared.sections(RULE.replace('\n', '\r\n')))


if __name__ == '__main__':
    unittest.main()
