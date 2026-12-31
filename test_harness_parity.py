"""Every Claude skill, subagent and hook has its Cursor and Gemini counterpart.

See "Harness parity" in AGENTS.md.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read_json(*parts):
    return json.loads(ROOT.joinpath(*parts).read_text(encoding='utf-8'))


def hook_scripts(commands):
    """The script path each hook command runs, e.g. tools/agent_commit_guard.py."""
    scripts = set()
    for command in commands:
        for word in command.replace('"', ' ').split():
            if word.endswith('.py'):
                scripts.add(word.replace('$CLAUDE_PROJECT_DIR/', ''))
    return scripts


class HarnessParity(unittest.TestCase):
    def test_instruction_files_import_agents_md(self):
        for name in ('CLAUDE.md', 'GEMINI.md'):
            with self.subTest(file=name):
                self.assertIn('@AGENTS.md', (ROOT / name).read_text(encoding='utf-8'))
        copilot = (ROOT / '.github' / 'copilot-instructions.md').read_text(encoding='utf-8')
        self.assertIn('AGENTS.md', copilot)

    def test_skills_and_agents_exist_for_cursor_and_gemini(self):
        gemini = (ROOT / 'GEMINI.md').read_text(encoding='utf-8')
        shared = [(p.parent.name, p.relative_to(ROOT).as_posix())
                  for p in (ROOT / '.claude' / 'skills').glob('*/SKILL.md')]
        shared += [(p.stem, p.relative_to(ROOT).as_posix())
                   for p in (ROOT / '.claude' / 'agents').glob('*.md')]
        self.assertTrue(shared)
        for name, path in shared:
            with self.subTest(name=name):
                rule = ROOT / '.cursor' / 'rules' / f'{name}.mdc'
                self.assertTrue(rule.is_file(), f'missing {rule.relative_to(ROOT)}')
                self.assertIn(path, rule.read_text(encoding='utf-8'))
                self.assertIn(path, gemini, f'GEMINI.md does not list {path}')

    def test_hooks_are_wired_for_cursor_and_gemini(self):
        claude = read_json('.claude', 'settings.json').get('hooks', {})
        cursor = read_json('.cursor', 'hooks.json').get('hooks', {})
        gemini = read_json('.gemini', 'settings.json').get('hooks', {})
        claude_scripts = hook_scripts(h['command'] for groups in claude.values()
                                      for group in groups for h in group['hooks'])
        cursor_scripts = hook_scripts(h['command'] for hooks in cursor.values() for h in hooks)
        gemini_scripts = hook_scripts(h['command'] for groups in gemini.values()
                                      for group in groups for h in group['hooks'])
        self.assertTrue(claude_scripts)
        self.assertLessEqual(claude_scripts, cursor_scripts)
        self.assertLessEqual(claude_scripts, gemini_scripts)


if __name__ == '__main__':
    unittest.main()
