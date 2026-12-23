"""Commit messages are a short summary with a Milestone trailer; agents must not bypass the check."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
import check_commit_message as ccm  # noqa: E402

SHORT = 'Rebound thrown flags off turret capsules\n\nMilestone: M2\n'
WITH_LINES = """Rebound thrown flags off turret capsules

Flags no longer lodge inside personal turrets.

Milestone: M2
Co-Authored-By: Someone <someone@example.com>
"""
KNOWN = {'M0', 'M2'}


class CommitMessageRules(unittest.TestCase):
    def test_short_summary_with_milestone_passes(self):
        self.assertEqual(ccm.problems(SHORT, KNOWN), [])
        self.assertEqual(ccm.problems(WITH_LINES, KNOWN), [])

    def test_no_explanation_body_is_required(self):
        self.assertEqual(ccm.problems('Rebound thrown flags off turret capsules\n'), [])

    def test_milestone_trailer_is_still_required(self):
        found = ccm.problems('Rebound thrown flags off turret capsules\n', KNOWN)
        self.assertTrue(any('Milestone: M<n>' in f for f in found))

    def test_placeholder_subject_and_missing_blank_line(self):
        found = ccm.problems('wip\nMilestone: M2\n', KNOWN)
        self.assertTrue(any('does not describe' in f for f in found))
        self.assertTrue(any('blank line' in f for f in found))

    def test_long_subject_is_rejected(self):
        found = ccm.problems('x' * 80 + '\n\nMilestone: M2\n', KNOWN)
        self.assertTrue(any('subject line is 80' in f for f in found))

    def test_verbose_diff_after_scissors_is_ignored(self):
        message = 'Adjust lobby timeout\n\n' + ccm.SCISSORS + '\nMilestone: M2\n'
        found = ccm.problems(message, KNOWN)
        self.assertTrue(any('Milestone: M<n>' in f for f in found))

    def test_git_merge_message_is_exempt(self):
        self.assertEqual(ccm.problems("Merge branch 'main' into fix/flags\n", KNOWN), [])

    def test_empty_message_is_rejected(self):
        self.assertEqual(ccm.problems('# only comments\n\n'), ['The commit message is empty.'])

    def test_template_has_no_explanation_sections(self):
        template = (ROOT / '.gitmessage').read_text(encoding='utf-8')
        for section in ('What:', 'Why:', 'Verification:'):
            self.assertNotIn(section, template)
        self.assertIn('Milestone:', template)


GUARD = ROOT / 'tools' / 'agent_commit_guard.py'


class NewBranchRange(unittest.TestCase):
    def refs(self, *names):
        from unittest import mock
        out = ''.join(f'refs/remotes/origin/{name}\n' for name in names)
        return mock.patch.object(ccm.subprocess, 'run',
                                 return_value=mock.Mock(stdout=out))

    def test_excludes_commits_already_on_other_remote_branches(self):
        with self.refs('HEAD', 'main', 'nemesis-live-base', 'issue-52-x'):
            self.assertEqual(ccm.new_branch_revisions('abc', 'issue-52-x'),
                             ['abc', '--not', 'refs/remotes/origin/main',
                              'refs/remotes/origin/nemesis-live-base'])

    def test_first_branch_on_a_remote_checks_everything(self):
        with self.refs('only-branch'):
            self.assertEqual(ccm.new_branch_revisions('abc', 'only-branch'), ['abc'])

    def test_workflow_uses_new_branch_mode(self):
        workflow = (ROOT / '.github' / 'workflows' / 'checks.yml').read_text(encoding='utf-8')
        self.assertIn('--new-branch "$AFTER" "$BRANCH"', workflow)
        self.assertIn('fetch-depth: 0', workflow)


class AgentCommitGuard(unittest.TestCase):
    def run_guard(self, command):
        payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}})
        return subprocess.run([sys.executable, str(GUARD)],
                              input=payload, capture_output=True, text=True)

    def run_cursor(self, command):
        payload = json.dumps({'command': command, 'cwd': str(ROOT)})
        result = subprocess.run([sys.executable, str(GUARD), '--format', 'cursor'],
                                input=payload, capture_output=True, text=True)
        return result.returncode, json.loads(result.stdout)

    def test_missing_hook_blocks_commits(self):
        import agent_commit_guard as guard
        work = lambda: 'nemesis-work'  # noqa: E731
        reason = guard.reason_to_block('git commit -F msg.txt', installed=lambda: False,
                                       branch=work)
        self.assertIn('install_git_hooks.py', reason)
        self.assertIsNone(guard.reason_to_block('git commit -F msg.txt', installed=lambda: True,
                                                branch=work))

    def test_commit_on_main_is_blocked(self):
        import agent_commit_guard as guard
        for command in ('git commit -F msg.txt', 'git add -A && git commit -m "x"'):
            with self.subTest(command=command):
                self.assertEqual(guard.reason_to_block(command, installed=lambda: True,
                                                       branch=lambda: 'main'),
                                 guard.ON_MAIN)

    def test_push_to_main_is_blocked(self):
        import agent_commit_guard as guard
        for command in ('git push origin main', 'git push -u origin main',
                        'git push origin HEAD:main', 'git push --force origin +work:main',
                        'git push origin refs/heads/main', 'git commit -F m && git push origin main'):
            with self.subTest(command=command):
                self.assertEqual(guard.reason_to_block(command, installed=lambda: True,
                                                       branch=lambda: 'work'),
                                 guard.PUSH_MAIN)
        for command in ('git push', 'git push origin', 'git push -u origin'):
            with self.subTest(command=command, branch='main'):
                self.assertEqual(guard.reason_to_block(command, branch=lambda: 'main'),
                                 guard.PUSH_MAIN)

    def test_test_and_production_are_protected_like_main(self):
        # dev/<login> -> test -> production -> main, by pull request only (#177).
        import agent_commit_guard as guard
        for command in ('git push origin test', 'git push origin HEAD:production',
                        'git push --force origin +dev/aoakeley:test',
                        'git push origin refs/heads/production'):
            with self.subTest(command=command):
                self.assertEqual(guard.reason_to_block(command, installed=lambda: True,
                                                       branch=lambda: 'dev/aoakeley'),
                                 guard.PUSH_MAIN)
        for checked_out in ('test', 'production'):
            with self.subTest(branch=checked_out):
                self.assertEqual(guard.reason_to_block('git push', branch=lambda: checked_out),
                                 guard.PUSH_MAIN)
                self.assertEqual(guard.reason_to_block('git commit -F m', installed=lambda: True,
                                                       branch=lambda: checked_out),
                                 guard.ON_MAIN)
        for command in ('git push origin dev/test', 'git push origin feature/production',
                        'git push origin testing'):
            with self.subTest(command=command):
                self.assertIsNone(guard.reason_to_block(command, branch=lambda: 'dev/aoakeley'))

    def test_push_of_other_branches_passes(self):
        import agent_commit_guard as guard
        for command in ('git push', 'git push -u origin nemesis-work',
                        'git push origin main-menu-fix', 'git push origin work:feature/main'):
            with self.subTest(command=command):
                self.assertIsNone(guard.reason_to_block(command, branch=lambda: 'nemesis-work'))

    def test_deleting_a_branch_is_blocked(self):
        # No branch is ever deleted; an unexpected branch is reported instead (#177).
        import agent_commit_guard as guard
        for command in ('git push origin --delete issue-12-fix', 'git push -d origin test',
                        'git push origin :issue-12-fix', 'git push origin +:dev/someone',
                        'git status && git push --delete origin production',
                        'gh pr merge 195 --merge --delete-branch', 'gh pr merge 195 -s -d',
                        'gh api -X DELETE repos/Tribes3-Modded/T3BackEndServer/git/refs/heads/test',
                        'gh api repos/o/r/git/refs/heads/x --method DELETE'):
            with self.subTest(command=command):
                self.assertEqual(guard.reason_to_block(command, installed=lambda: True,
                                                       branch=lambda: 'dev/aoakeley'),
                                 guard.DELETE_BRANCH)

    def test_ordinary_pushes_merges_and_api_calls_still_pass(self):
        import agent_commit_guard as guard
        for command in ('git push origin dev/aoakeley', 'git push --dry-run origin dev/aoakeley',
                        'git push -u origin dev/aoakeley', 'git push origin HEAD:dev/aoakeley',
                        'gh pr merge 195 --merge', 'gh api repos/o/r/git/refs/heads/test',
                        'gh api -X DELETE repos/o/r/issues/comments/5', 'git branch -d local-only'):
            with self.subTest(command=command):
                self.assertIsNone(guard.reason_to_block(command, installed=lambda: True,
                                                        branch=lambda: 'dev/aoakeley'))

    def test_cursor_format_denies_bypass_with_json(self):
        code, answer = self.run_cursor('git commit --no-verify -m "x"')
        self.assertEqual(code, 0)  # Cursor reads the JSON (T3BackEndServer#1002)
        self.assertEqual(answer['permission'], 'deny')
        self.assertIn('commit-msg hook', answer['agent_message'])

    def test_cursor_format_allows_other_commands(self):
        self.assertEqual(self.run_cursor('git status'), (0, {'permission': 'allow'}))

    def test_agent_configs_point_at_the_shared_guard(self):
        claude = json.loads((ROOT / '.claude' / 'settings.json').read_text(encoding='utf-8'))
        cursor = json.loads((ROOT / '.cursor' / 'hooks.json').read_text(encoding='utf-8'))
        claude_cmd = claude['hooks']['PreToolUse'][0]['hooks'][0]['command']
        cursor_cmd = cursor['hooks']['beforeShellExecution'][0]['command']
        self.assertIn('tools/agent_commit_guard.py', claude_cmd)
        self.assertIn('tools/agent_commit_guard.py --format cursor', cursor_cmd)

    def test_non_commit_commands_pass(self):
        self.assertEqual(self.run_guard('git status && git diff --staged').returncode, 0)

    def test_bypass_flags_are_blocked(self):
        for command in ('git commit --no-verify -m "x"', 'git commit -nm "x"',
                        'git add -A && git commit -n -F msg.txt',
                        'git -c core.hooksPath=/dev/null commit -F msg.txt'):
            with self.subTest(command=command):
                result = self.run_guard(command)
                self.assertEqual(result.returncode, 2)
                self.assertIn('commit-msg hook', result.stderr)

    def test_flag_text_inside_message_is_not_a_bypass(self):
        import agent_commit_guard as guard
        command = 'git commit -m "Explain why -n was removed" --amend'
        # Only a missing hook may block this command; the -n in the message is never a bypass.
        work = lambda: 'nemesis-work'  # noqa: E731
        self.assertIsNone(guard.reason_to_block(command, installed=lambda: True, branch=work))
        self.assertEqual(guard.reason_to_block(command, installed=lambda: False, branch=work),
                         guard.NOT_INSTALLED)
        self.assertNotIn(guard.BYPASS, self.run_guard(command).stderr)


if __name__ == '__main__':
    unittest.main()
